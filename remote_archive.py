"""Selective HTTP Range downloads from remote ZIP archives (pzb --get behavior)."""
import stat
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path

from archive_reader import RangeReader
from local_documents import safe_file_parts, safe_parent


@dataclass(frozen=True)
class FileDownloadProgress:
    """Network bytes received for one ZIP member, before decompression."""

    name: str
    downloaded: int
    size: int
    status: str


def selected_remote_files(entries, selected):
    """Expand selected ZIP directories and include files of any safe file type."""
    if not selected:
        return []
    files = set(selected)
    folders = tuple(name for name in files if name.endswith("/") and safe_file_parts(name[:-1]))
    return list(dict.fromkeys(
        name for name, _, _, is_dir in entries
        if not is_dir and (name in files or name.startswith(folders)) and safe_file_parts(name)
    ))


def download_remote_files(url, selected, directory, progress, cancel, preserve=False,
                          credentials=None, ca_file=None, expected_version=None, file_progress=None):
    """Stream selected members to a chosen directory, checking ZIP CRC and never overwriting."""
    destination = Path(directory).resolve()
    if not destination.is_dir():
        raise ValueError("保存目录不存在")
    names = list(dict.fromkeys(selected))
    succeeded = []
    failed = []
    done_bytes = 0
    if not names or cancel.is_set():
        return succeeded, failed
    with RangeReader(url, credentials, ca_file, cancel=cancel) as reader, zipfile.ZipFile(reader) as archive:
        if expected_version is not None and reader.version != expected_version:
            raise OSError("远程文件已变化，请重新解析。")
        infos = {name: archive.getinfo(name) for name in names if name in archive.NameToInfo}
        total_bytes = sum(info.file_size for info in infos.values())
        for index, name in enumerate(names):
            if cancel.is_set():
                break
            output = None
            info = infos.get(name)
            size = info.file_size if info is not None else 0
            transfer_size = info.compress_size if info is not None else 0
            count = 0
            received = 0
            last_update = 0.0
            if file_progress is not None:
                file_progress(FileDownloadProgress(name, received, transfer_size, "downloading"))
            try:
                if info is None:
                    raise ValueError("压缩包中找不到该文件")
                parts = safe_file_parts(name)
                mode = stat.S_IFMT(info.external_attr >> 16)
                if not parts or info.is_dir() or mode not in (0, stat.S_IFREG) or info.flag_bits & 1:
                    raise ValueError("仅支持普通、未加密且路径安全的文件")
                parent = safe_parent(destination, parts[:-1]) if preserve else destination
                base = Path(parts[-1])
                candidate = parent / base
                number = 1
                while True:
                    try:
                        out = candidate.open("xb")
                        output = candidate
                        break
                    except FileExistsError:
                        candidate = parent / f"{base.stem} ({number}){base.suffix}"
                        number += 1
                reader.block_size = 0
                try:
                    with out, archive.open(info) as source:
                        # Read ahead only after the member header, within its compressed data.
                        data_start = reader.tell()
                        reader.read_ahead_end = data_start + transfer_size
                        reader.block_size = min(4 * 1024 * 1024, max(reader.BLOCK, transfer_size))
                        if file_progress is not None:
                            last_transfer_update = 0.0

                            def report_transfer(position):
                                nonlocal received, last_transfer_update
                                received = position - data_start
                                now = time.monotonic()
                                if now - last_transfer_update >= 0.15:
                                    file_progress(FileDownloadProgress(name, received, transfer_size, "downloading"))
                                    last_transfer_update = now

                            reader.read_progress = report_transfer
                        while True:
                            if cancel.is_set():
                                raise InterruptedError("已取消")
                            chunk = source.read(1024 * 1024)
                            if not chunk:
                                break
                            if count + len(chunk) > size:
                                raise ValueError("文件大小不一致")
                            out.write(chunk)
                            count += len(chunk)
                            done_bytes += len(chunk)
                            now = time.monotonic()
                            if now - last_update >= 0.15:
                                progress(index, len(names), done_bytes, total_bytes)
                                last_update = now
                        if count != size:
                            raise ValueError("文件大小不一致")
                finally:
                    reader.read_ahead_end = None
                    reader.block_size = reader.BLOCK
                    reader.read_progress = None
                if cancel.is_set():
                    raise InterruptedError("已取消")
                succeeded.append(str(candidate))
            except Exception as exc:
                if output is not None:
                    try:
                        output.unlink(missing_ok=True)
                    except OSError as cleanup_error:
                        exc = OSError(f"{exc}；清理未完成文件失败：{cleanup_error}")
                if isinstance(exc, InterruptedError) and cancel.is_set():
                    if file_progress is not None:
                        file_progress(FileDownloadProgress(name, received, transfer_size, "cancelled"))
                    break
                failed.append((name, str(exc)))
                status = "failed"
            else:
                status = "completed"
                received = transfer_size
            if file_progress is not None:
                file_progress(FileDownloadProgress(name, received, transfer_size, status))
            progress(index + 1, len(names), done_bytes, total_bytes)
    return succeeded, failed
