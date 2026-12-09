"""Index and selectively extract TAR archives through a sequential reader."""

import bz2
from contextlib import ExitStack, contextmanager
import gzip
import lzma
import os
from pathlib import Path
import shutil
import tarfile
import tempfile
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


def download_tar(url, progress, cancel, credentials=None, ca_file=None):
    """Return a temporary, seekable file containing one complete HTTP response."""
    check_cancel(cancel)
    connection = ArchiveHTTP(url, credentials, ca_file)
    temporary = tempfile.TemporaryFile(prefix="nexora-tar-")
    try:
        with connection.open() as response:
            if response.status != 200:
                raise OSError("服务器未返回完整的 TAR 压缩包")
            length = response.headers.get("Content-Length")
            size = int(length) if length is not None else None
            if size is not None:
                if size <= 0:
                    raise OSError("TAR 压缩包大小无效")
                if size > shutil.disk_usage(tempfile.gettempdir()).free:
                    raise OSError("临时目录空间不足，无法缓存整个 TAR 压缩包")
            received = 0
            progress(received, size)
            last_report = time.monotonic()
            while True:
                check_cancel(cancel)
                block = response.read1(CHUNK)
                if not block:
                    break
                temporary.write(block)
                received += len(block)
                now = time.monotonic()
                if now - last_report >= .15:
                    progress(received, size)
                    last_report = now
            if size is not None and received != size:
                raise OSError(f"TAR 压缩包下载不完整（{received}/{size} 字节）")
            check_cancel(cancel)
            progress(received, size)
            check_cancel(cancel)
        temporary.seek(0)
        return temporary
    except BaseException:
        temporary.close()
        raise


class CancellableReader:
    def __init__(self, stream, cancel):
        self.stream = stream
        self.cancel = cancel

    def read(self, size):
        check_cancel(self.cancel)
        return self.stream.read(size)


@contextmanager
def open_tar(stream, cancel):
    check_cancel(cancel)
    stream.seek(0)
    header = stream.read(6)
    stream.seek(0)
    with ExitStack() as stack:
        if header.startswith(b"\x1f\x8b"):
            stream = stack.enter_context(gzip.GzipFile(fileobj=stream, mode="rb"))
        elif header.startswith(b"BZh"):
            stream = stack.enter_context(bz2.BZ2File(stream))
        elif header.startswith(b"\xfd7zXZ\x00"):
            stream = stack.enter_context(lzma.LZMAFile(stream))
        reader = CancellableReader(stream, cancel)
        archive = stack.enter_context(tarfile.open(fileobj=reader, mode="r|", bufsize=64 * 1024))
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


def list_tar(stream, cancel):
    """List safe regular files and directories, including implicit ancestors."""
    rows = {}
    version = tar_version(stream)
    with open_tar(stream, cancel) as (archive, reader):
        for member in members(archive, cancel):
            if not (member.isfile() or member.isdir()):
                continue
            parts = member_parts(member)
            if not parts:
                continue
            for length in range(1, len(parts)):
                parent = "/".join(parts[:length]) + "/"
                rows.setdefault(parent, (parent, 0, None, True))
            name = "/".join(parts) + ("/" if member.isdir() else "")
            rows.setdefault(name, (name, member.size, None, member.isdir()))
        # Consume the compression trailer even if tar stops at the first zero block.
        while reader.read(CHUNK):
            pass
    if tar_version(stream) != version:
        raise OSError("TAR 压缩包已变化，请重新解析")
    return list(rows.values()), version


def extract_tar(stream, selected_sizes, directory, progress, cancel, *, preserve=False,
                expected_version=None, file_progress=None):
    """Scan once in archive order and write only the requested regular files."""
    success, failures = [], []
    if not selected_sizes or cancel.is_set():
        return success, failures
    if expected_version is not None and expected_version != tar_version(stream):
        raise OSError("TAR 压缩包已变化，请重新解析")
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
