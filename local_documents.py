"""Local document extraction, deliberately isolated from remote archives."""
import stat
import zipfile
from pathlib import Path

DOCUMENT_TYPES=frozenset({".txt",".md",".csv",".tsv",".json",".pdf",".docx",".xlsx",".pptx",".odt",".ods",".odp",".png",".jpg",".jpeg",".gif",".webp",".bmp",".wav",".mp3",".mp4",".mov"})
MAX_FILE=512*1024*1024
MAX_BATCH=2*1024*1024*1024

def safe_file_parts(name):
    if not isinstance(name,str) or not name or name.startswith("/") or name.endswith("/"):
        return None
    parts=name.split("/")
    for part in parts:
        if not part or part in (".","..") or any(ord(c)<32 or c in '<>:"/\\|?*' for c in part) or part.rstrip(" .")!=part:
            return None
        if part.split(".")[0].upper() in {"CON","PRN","AUX","NUL",*(f"COM{i}" for i in range(1,10)),*(f"LPT{i}" for i in range(1,10))}:
            return None
    return tuple(parts)

def document_parts(name):
    parts=safe_file_parts(name)
    return parts if parts and Path(parts[-1]).suffix.lower() in DOCUMENT_TYPES else None

def document_name(name):
    parts=document_parts(name)
    return parts[-1] if parts else None

def selected_documents(entries,selected):
    files=set(name for name in selected if document_name(name))
    folders=tuple(name for name in selected if name.endswith("/"))
    return list(dict.fromkeys(row[0] for row in entries if not row[3] and document_name(row[0]) and (row[0] in files or row[0].startswith(folders))))

def safe_parent(root,parts):
    parent=root
    for part in parts:
        candidate=parent/part
        if candidate.is_symlink():raise ValueError("目标目录包含符号链接")
        candidate.mkdir(exist_ok=True)
        if candidate.is_symlink() or not candidate.is_dir():raise ValueError("目标目录不可用")
        parent=candidate
    return parent

def open_unique_output(destination, parts, preserve):
    parent = safe_parent(destination, parts[:-1]) if preserve else destination
    base = Path(parts[-1])
    candidate = parent / base
    number = 1
    while True:
        try:
            return candidate, candidate.open("xb")
        except FileExistsError:
            candidate = parent / f"{base.stem} ({number}){base.suffix}"
            number += 1

def extract_documents(archive_path, selected, directory, progress, cancel, preserve=False):
    """Extract ordinary files from a local ZIP, never overwrite existing data."""
    path=Path(archive_path)
    if not path.is_file():raise ValueError("请先打开本地 ZIP 压缩包")
    destination=Path(directory).resolve()
    if not destination.is_dir():raise ValueError("保存目录不存在")
    names=list(dict.fromkeys(selected))
    succeeded=[]; failed=[]
    with zipfile.ZipFile(path) as archive:
        total=0
        for index,name in enumerate(names):
            if cancel.is_set():break
            output=None
            try:
                info=archive.getinfo(name);parts=document_parts(name);base=parts[-1] if parts else None
                mode=info.external_attr>>16
                if not base or info.is_dir() or stat.S_ISLNK(mode) or info.flag_bits&1:
                    raise ValueError("仅支持普通本地文档、图片与媒体文件")
                if info.file_size>MAX_FILE or total+info.file_size>MAX_BATCH:
                    raise ValueError("超出文件或本批大小限制")
                output,out=open_unique_output(destination,parts,preserve)
                total+=info.file_size
                count=0
                with out,archive.open(info) as source:
                    while True:
                        if cancel.is_set():raise InterruptedError("已取消")
                        chunk=source.read(1024*1024)
                        if not chunk:break
                        count+=len(chunk)
                        if count>info.file_size:raise ValueError("文件大小不一致")
                        out.write(chunk)
                    if count!=info.file_size:raise ValueError("文件大小不一致")
                succeeded.append(str(output));output=None
            except Exception as exc:
                if output is not None:
                    try:output.unlink()
                    except OSError:pass
                failed.append((name,str(exc)))
            progress(index+1,len(names))
    return succeeded,failed
