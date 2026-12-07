"""Read-only, bounded file operations for the Hex workspace."""

import os
import stat
import struct
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

BLOCK_SIZE = 1024 * 1024


@dataclass(frozen=True)
class BinaryFile:
    path: Path
    size: int
    modified_ns: int

    @classmethod
    def from_path(cls, path):
        resolved = Path(path).expanduser().resolve(strict=True)
        info = resolved.stat()
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("请选择普通文件")
        return cls(resolved, info.st_size, info.st_mtime_ns)

    @contextmanager
    def open(self):
        with self.path.open("rb") as stream:
            self.check(stream)
            yield stream
            self.check(stream)

    def check(self, stream):
        info = os.fstat(stream.fileno())
        if (info.st_size, info.st_mtime_ns) != (self.size, self.modified_ns):
            raise OSError(f"{self.path.name} 已被修改，请重新打开")

    def read(self, offset, length):
        with self.open() as stream:
            return read_at(stream, offset, length)


def read_at(stream, offset, length):
    stream.seek(offset)
    return stream.read(length)


def windows(start, stop, backwards=False):
    """Yield bounded, non-overlapping ranges of candidate offsets."""
    while start < stop:
        if backwards:
            left = max(start, stop - BLOCK_SIZE)
            yield left, stop
            stop = left
        else:
            right = min(stop, start + BLOCK_SIZE)
            yield start, right
            start = right


def find_bytes(document, needle, offset, backwards, cancel):
    if not needle:
        raise ValueError("请输入搜索内容")
    last = document.size - len(needle)
    start, stop = (0, min(last, offset) + 1) if backwards else (max(0, offset), last + 1)
    with document.open() as stream:
        for left, right in windows(start, stop, backwards):
            if cancel.is_set():
                return None
            data = read_at(stream, left, right - left + len(needle) - 1)
            match = data.rfind(needle) if backwards else data.find(needle)
            if match >= 0:
                return left + match
    return None


def count_differences(primary, secondary, cancel):
    common = min(primary.size, secondary.size)
    changed = 0
    with primary.open() as left, secondary.open() as right:
        for start, stop in windows(0, common):
            if cancel.is_set():
                return None
            a, b = left.read(stop - start), right.read(stop - start)
            if a != b:
                changed += sum(x != y for x, y in zip(a, b))
    return changed, primary.size - common, secondary.size - common


def find_difference(primary, secondary, offset, backwards, cancel):
    if cancel.is_set():
        return None
    common = min(primary.size, secondary.size)
    end = max(primary.size, secondary.size)
    if backwards and offset >= common and end > common:
        return min(offset, end - 1)
    start, stop = (0, min(offset + 1, common)) if backwards else (max(0, offset), common)
    with primary.open() as left, secondary.open() as right:
        for first, last in windows(start, stop, backwards):
            if cancel.is_set():
                return None
            a = read_at(left, first, last - first)
            b = read_at(right, first, last - first)
            if a != b:
                if len(a) != last - first or len(b) != last - first:
                    raise OSError("文件大小已改变，请重新打开")
                indices = range(len(a) - 1, -1, -1) if backwards else range(len(a))
                return first + next(i for i in indices if a[i] != b[i])
    if not backwards and end > common and offset < end and not cancel.is_set():
        return max(offset, common)
    return None


def inspect_bytes(data, endian):
    values = {}
    prefix = "<" if endian == "little" else ">"
    for width in (1, 2, 4, 8):
        if len(data) >= width:
            group = data[:width]
            values[f"u{8 * width}"] = str(int.from_bytes(group, endian))
            values[f"i{8 * width}"] = str(int.from_bytes(group, endian, signed=True))
    for width, code in ((4, "f"), (8, "d")):
        if len(data) >= width:
            values[f"f{8 * width}"] = format(struct.unpack(prefix + code, data[:width])[0], ".7g")
    return values


def utf8_cells(data):
    """Keep one display cell per input byte, including UTF-8 continuation cells."""
    cells = []
    for char in data.decode("utf-8", errors="surrogateescape"):
        width = len(char.encode("utf-8", errors="surrogateescape"))
        cells.append(char if char.isprintable() else "·")
        cells.extend([""] * (width - 1))
    return cells
