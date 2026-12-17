"""PzbFlow — general-purpose, read-only ZIP directory browser."""
import io
import base64
import re
import ssl
import zipfile
from urllib.parse import urlsplit
from urllib.request import Request, urlopen, build_opener, HTTPSHandler, HTTPRedirectHandler
from urllib.error import HTTPError
import certifi
from nexora_version import VERSION

class NoAuthRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise HTTPError(req.full_url,code,"认证连接不跟随重定向",headers,fp)

class ArchiveHTTP:
    def __init__(self, url, credentials=None, ca_file=None):
        p = urlsplit(url)
        if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password:
            raise ValueError("请输入有效的 HTTP(S) 压缩包地址。")
        if (credentials or ca_file) and p.scheme!="https":raise ValueError("认证和自定义 CA 仅支持 HTTPS")
        self.url = url
        self.context = ssl.create_default_context(cafile=certifi.where())
        if ca_file:self.context.load_verify_locations(cafile=ca_file)
        self.headers = {"Accept-Encoding": "identity", "User-Agent": f"Nexora/{VERSION}"}
        if credentials:
            username,password=credentials
            if not username or ":" in username:raise ValueError("用户名无效")
            self.headers["Authorization"]="Basic "+base64.b64encode((username+":"+password).encode("utf-8")).decode("ascii")
        self.opener=build_opener(HTTPSHandler(context=self.context),NoAuthRedirect()) if credentials or ca_file else None

    def open(self, **headers):
        request=Request(self.url,headers=self.headers | headers)
        return self.opener.open(request,timeout=15) if self.opener else urlopen(request,timeout=15,context=self.context)

class RangeReader(io.RawIOBase):
    """Seekable, bounded HTTP reader. Never silently download an entire archive."""
    BLOCK = 256 * 1024
    MAX_READ = 64 * 1024 * 1024
    def __init__(self, url, credentials=None, ca_file=None, cancel=None):
        super().__init__()
        self.connection = ArchiveHTTP(url, credentials, ca_file)
        self.pos = 0
        self.cache_start = -1
        self.cache = b""
        self.cancel = cancel
        self.block_size = self.BLOCK
        self.read_ahead_end = None
        self.read_progress = None
        self.validator = None
        _, total, validator = self._request(0, 0)
        self.size = total
        self.validator = validator
    @property
    def version(self):
        return self.size, self.validator

    def _request(self, start, end):
        if self.cancel is not None and self.cancel.is_set():
            raise InterruptedError("已取消")
        headers = {"Range": f"bytes={start}-{end}"}
        if self.validator and not self.validator.startswith("W/"):
            headers["If-Range"] = self.validator
        with self.connection.open(**headers) as response:
            if response.status != 206:
                if "If-Range" in headers and response.status == 200:
                    raise OSError("远程文件已变化，请重新解析。")
                raise OSError("源站未返回 HTTP 206；不支持按需读取。")
            match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", response.headers.get("Content-Range", ""))
            if not match:
                raise OSError("无效的 Content-Range。")
            a,b,total = map(int, match.groups())
            if a != start or b != end or total <= b:
                raise OSError("响应范围与请求不一致。")
            v = response.headers.get("ETag") or response.headers.get("Last-Modified")
            if self.validator and v != self.validator:
                raise OSError("远程文件已变化，请重新解析。")
            if hasattr(self, "size") and total != self.size:
                raise OSError("远程文件大小已变化。")
            length = end - start + 1
            data = self._read_response(response, start, length)
            if len(data) != length:
                raise OSError("远程文件数据不完整。")
            if self.cancel is not None and self.cancel.is_set():
                raise InterruptedError("已取消")
            return data,total,v

    def _read_response(self, response, start, length):
        if self.cancel is None and self.read_progress is None:
            return response.read(length + 1)
        data = bytearray()
        while len(data) <= length:
            if self.cancel is not None and self.cancel.is_set():
                raise InterruptedError("已取消")
            chunk = response.read1(min(64 * 1024, length + 1 - len(data)))
            if not chunk:
                break
            data.extend(chunk)
            if self.read_progress is not None and len(data) <= length:
                self.read_progress(start + len(data))
        return data

    def readable(self): return True
    def seekable(self): return True
    def tell(self): return self.pos
    def seek(self, offset, whence=io.SEEK_SET):
        pos=offset if whence==io.SEEK_SET else self.pos+offset if whence==io.SEEK_CUR else self.size+offset if whence==io.SEEK_END else -1
        if pos < 0: raise ValueError("Invalid seek")
        self.pos=pos
        return pos
    def read(self, size=-1):
        if self.closed: raise ValueError("Reader closed")
        count=max(0,self.size-self.pos) if size is None or size<0 else max(0,min(size,self.size-self.pos))
        if count > self.MAX_READ: raise OSError("ZIP 目录超过单次读取上限。")
        output=bytearray()
        while count:
            if not self.cache_start <= self.pos < self.cache_start+len(self.cache):
                end=min(self.size-1,self.pos+max(self.block_size,min(count,self.MAX_READ))-1)
                if self.read_ahead_end is not None:
                    end=min(end,self.read_ahead_end-1)
                    if end<self.pos:raise OSError("ZIP 成员读取范围超出预期。")
                self.cache,_,_=self._request(self.pos,end)
                self.cache_start=self.pos
            offset=self.pos-self.cache_start
            take=min(count,len(self.cache)-offset)
            output.extend(self.cache[offset:offset+take])
            self.pos+=take
            count-=take
        return bytes(output)
    def readinto(self, buffer):
        data=self.read(len(buffer));buffer[:len(data)]=data;return len(data)

def list_archive(source, remote, credentials=None, ca_file=None):
    if remote:
        rows, _ = list_remote_archive(source, credentials, ca_file)
        return rows
    with zipfile.ZipFile(source) as archive:
        return [(f.filename,f.file_size,f.compress_size,f.is_dir()) for f in archive.infolist()]


def list_remote_archive(url, credentials=None, ca_file=None, cancel=None):
    with RangeReader(url, credentials, ca_file, cancel=cancel) as reader, zipfile.ZipFile(reader) as archive:
        rows = [(f.filename, f.file_size, f.compress_size, f.is_dir()) for f in archive.infolist()]
        return rows, reader.version

def filter_entries(entries, term, regex=False):
    if not term: return entries
    matcher = re.compile(term,re.I).search if regex else lambda value: term.casefold() in value.casefold()
    return [entry for entry in entries if matcher(entry[0])]


def filter_directory(entries, path="", recursive=True):
    """Filter the existing directory index, not archive contents."""
    prefix=path.strip().strip("/")
    if prefix:prefix+="/"
    result=[]
    for row in entries:
        name=row[0]
        if not name.startswith(prefix) or name==prefix:continue
        relative=name[len(prefix):].rstrip("/")
        if recursive or "/" not in relative:result.append(row)
    return result
