"""Index and selectively extract TAR archives through a sequential reader."""

import bz2
from contextlib import ExitStack, contextmanager
import gzip
import lzma
import os
from pathlib import Path
import tarfile
import time

from archive_reader import ArchiveHTTP
from local_documents import open_unique_output, safe_file_parts
from remote_archive import FileDownloadProgress


TAR_SUFFIXES = (".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz", ".tbz2", ".tar.xz", ".txz")
CHUNK = 1024 * 1024


def check_cancel(cancel):
    if cancel.is_set():
        raise InterruptedError("已取消")


def tar_version(stream):
    info = os.fstat(stream.fileno())
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


@contextmanager
def remote_tar_response(url, cancel, credentials=None, ca_file=None, *, expected_version=None, progress=None):
    """Open a sequential HTTP response, verifying the archive identity when available."""
    check_cancel(cancel)
    connection = ArchiveHTTP(url, credentials, ca_file)
    with connection.open() as response:
        if response.status != 200:
            raise OSError("服务器未返回完整的 TAR 数据流")
        length = response.headers.get("Content-Length")
        size = int(length) if length is not None else None
        if size is not None and size <= 0:
            raise OSError("TAR 压缩包大小无效")
        version = size, response.headers.get("ETag"), response.headers.get("Last-Modified")
        if expected_version is not None and version != expected_version:
            raise OSError("远程 TAR 压缩包已变化，请重新预览")
        stream = CancellableReader(response, cancel, progress=progress, size=size)
        yield stream, version


class CancellableReader:
    def __init__(self, stream, cancel, prefix=b"", *, progress=None, size=None):
        self.stream = stream
        self.cancel = cancel
        self.prefix = prefix
        self.progress = progress
        self.size = size
        self.received = 0
        self.last_report = 0.0

    def seekable(self):
        return False

    def read(self, size=-1):
        check_cancel(self.cancel)
        if self.prefix:
            count = len(self.prefix) if size < 0 else min(size, len(self.prefix))
            prefix, self.prefix = self.prefix[:count], self.prefix[count:]
            if size == count:
                return prefix
            return prefix + self.stream.read(size - count if size >= 0 else -1)
        data = self.stream.read(size)
        check_cancel(self.cancel)
        if size != 0 and (self.progress is not None or self.size is not None):
            self.received += len(data)
            if not data and self.size is not None and self.received != self.size:
                raise OSError(f"TAR 数据流不完整（{self.received}/{self.size} 字节）")
            if self.progress is not None:
                now = time.monotonic()
                if not data or now - self.last_report >= .15:
                    self.progress(self.received, self.size)
                    self.last_report = now
        return data


@contextmanager
def open_tar(stream, cancel):
    check_cancel(cancel)
    header = stream.read(6)
    source = CancellableReader(stream, cancel, header)
    with ExitStack() as stack:
        if header.startswith(b"\x1f\x8b"):
            source = stack.enter_context(gzip.GzipFile(fileobj=source, mode="rb"))
        elif header.startswith(b"BZh"):
            source = stack.enter_context(bz2.BZ2File(source))
        elif header.startswith(b"\xfd7zXZ\x00"):
            source = stack.enter_context(lzma.LZMAFile(source))
        reader = CancellableReader(source, cancel)
        archive = stack.enter_context(tarfile.open(fileobj=reader, mode="r|", bufsize=16 * 1024))
        yield archive, reader


def members(archive, cancel):
    while True:
        check_cancel(cancel)
        member = archive.next()
        if member is None:
            return
        # Extraction is sequential and never needs to retain old TarInfo objects.
        archive.members.clear()
        yield member


def member_parts(member):
    name = member.name
    while name.startswith("./"):
        name = name[2:]
    return safe_file_parts(name.rstrip("/") if member.isdir() else name)


def directory_rows(archive, cancel):
    seen = set()
    for member in members(archive, cancel):
        if not (member.isfile() or member.isdir()) or not (parts := member_parts(member)):
            continue
        for length in range(1, len(parts)):
            parent = "/".join(parts[:length]) + "/"
            if parent not in seen:
                seen.add(parent)
                yield parent, 0, None, True
        is_dir = member.isdir()
        name = "/".join(parts) + ("/" if is_dir else "")
        if name not in seen:
            seen.add(name)
            yield name, member.size, None, is_dir


def list_tar(stream, cancel):
    """List safe regular files and directories, including implicit ancestors."""
    version = tar_version(stream)
    stream.seek(0)
    with open_tar(stream, cancel) as (archive, reader):
        rows = list(directory_rows(archive, cancel))
        # Consume the compression trailer even if tar stops at the first zero block.
        while reader.read(CHUNK):
            pass
    if tar_version(stream) != version:
        raise OSError("TAR 压缩包已变化，请重新解析")
    return rows, version


def preview_remote_tar(url, cancel, opened, found, progress, credentials=None, ca_file=None):
    """Emit rows while scanning the remote archive, without retaining its contents."""
    with remote_tar_response(url, cancel, credentials, ca_file, progress=progress) as (stream, version):
        with open_tar(stream, cancel) as (archive, reader):
            opened(version)
            batch = []
            last_report = 0.0
            first_file = True
            try:
                for row in directory_rows(archive, cancel):
                    batch.append(row)
                    now = time.monotonic()
                    is_file = not row[3]
                    if (first_file and is_file) or row[1] >= 64 * 1024 or len(batch) >= 128 or now - last_report >= .15:
                        found(batch)
                        batch = []
                        last_report = now
                    if is_file:
                        first_file = False
            finally:
                if batch:
                    found(batch)
            while reader.read(CHUNK):
                pass


def extract_tar(stream, selected_sizes, directory, progress, cancel, *, preserve=False,
                expected_version=None, file_progress=None):
    """Scan once in archive order and write only the requested regular files."""
    success, failures = [], []
    if not selected_sizes or cancel.is_set():
        return success, failures
    if expected_version is not None and expected_version != tar_version(stream):
        raise OSError("TAR 压缩包已变化，请重新解析")
    if stream.seekable():
        stream.seek(0)
    destination = Path(directory).resolve()
    if not destination.is_dir():
        raise ValueError("保存目录不存在")
    remaining = dict(selected_sizes)
    total = sum(remaining.values())
    done = 0
    try:
        with open_tar(stream, cancel) as (archive, _):
            for member in members(archive, cancel):
                if not member.isfile() or not (parts := member_parts(member)):
                    continue
                name = "/".join(parts)
                if name not in remaining:
                    continue
                size = remaining.pop(name)
                count = 0
                output = None
                if file_progress is not None:
                    file_progress(FileDownloadProgress(name, count, size, "downloading"))
                status = "completed"
                try:
                    if member.size != size:
                        raise OSError("TAR 文件大小已变化，请重新解析")
                    source = archive.extractfile(member)
                    with source:
                        output, out = open_unique_output(destination, parts, preserve)
                        last_report = 0.0
                        with out:
                            while count < size:
                                check_cancel(cancel)
                                block = source.read(min(CHUNK, size - count))
                                if not block:
                                    raise OSError("TAR 文件数据不完整")
                                out.write(block)
                                count += len(block)
                                now = time.monotonic()
                                if now - last_report >= .15:
                                    progress(len(success) + len(failures), len(selected_sizes), done + count, total)
                                    if file_progress is not None:
                                        file_progress(FileDownloadProgress(name, count, size, "downloading"))
                                    last_report = now
                    check_cancel(cancel)
                    success.append(str(output))
                    done += size
                except Exception as exc:
                    if output is not None:
                        output.unlink(missing_ok=True)
                    if cancel.is_set():
                        if file_progress is not None:
                            file_progress(FileDownloadProgress(name, count, size, "cancelled"))
                        break
                    failures.append((name, str(exc)))
                    status = "failed"
                if file_progress is not None:
                    file_progress(FileDownloadProgress(name, count, size, status))
                progress(len(success) + len(failures), len(selected_sizes), done, total)
                if not remaining:
                    break
    except InterruptedError:
        if not cancel.is_set():
            raise
    if not cancel.is_set():
        failures.extend((name, "TAR 压缩包中找不到该文件") for name in remaining)
    return success, failures
