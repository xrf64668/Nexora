"""Local document extraction, deliberately isolated from remote archives."""
import stat
import zipfile
from pathlib import Path, PurePosixPath

DOCUMENT_TYPES=frozenset({".txt",".md",".csv",".tsv",".json",".pdf",".docx",".xlsx",".pptx",".odt",".ods",".odp",".png",".jpg",".jpeg",".gif",".webp",".bmp",".wav",".mp3",".mp4",".mov"})
MAX_FILE=512*1024*1024
MAX_BATCH=2*1024*1024*1024

def document_name(name):
    p=PurePosixPath(name)
    if p.is_absolute() or ".." in p.parts or "\\" in name or ":" in name or name.endswith("/"):
        return None
    base=p.name
    if not base or Path(base).suffix.lower() not in DOCUMENT_TYPES:
        return None
    if any(ord(c)<32 or c in '<>:"/\\|?*' for c in base) or base.rstrip(" .")!=base:
        return None
    if base.split(".")[0].upper() in {"CON","PRN","AUX","NUL",*(f"COM{i}" for i in range(1,10)),*(f"LPT{i}" for i in range(1,10))}:
        return None
    return base

def extract_documents(archive_path, selected, directory, progress, cancel):
    """Extract ordinary files from a local ZIP, never overwrite existing data."""
    path=Path(archive_path)
    if not path.is_file():raise ValueError("请先打开本地 ZIP 压缩包")
    destination=Path(directory)
    if not destination.is_dir():raise ValueError("保存目录不存在")
    names=list(dict.fromkeys(selected))
    succeeded=[]; failed=[]
    with zipfile.ZipFile(path) as archive:
        total=0
        for index,name in enumerate(names):
            if cancel.is_set():break
            output=None
            try:
                info=archive.getinfo(name);base=document_name(name)
                mode=info.external_attr>>16
                if not base or info.is_dir() or stat.S_ISLNK(mode) or info.flag_bits&1:
                    raise ValueError("仅支持普通本地文档、图片与媒体文件")
                if info.file_size>MAX_FILE or total+info.file_size>MAX_BATCH:
                    raise ValueError("超出文件或本批大小限制")
                stem,suffix=Path(base).stem,Path(base).suffix
                candidate=destination/base
                i=1
                while True:
                    try:
                        out=candidate.open("xb");output=candidate;break
                    except FileExistsError:
                        candidate=destination/f"{stem} ({i}){suffix}";i+=1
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
                succeeded.append(str(candidate));output=None
            except Exception as exc:
                if output is not None:
                    try:output.unlink()
                    except OSError:pass
                failed.append((name,str(exc)))
            progress(index+1,len(names))
    return succeeded,failed
