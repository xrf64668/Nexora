"""Read official upstream release metadata. Does not invoke or install pzb."""
import json
import re
import ssl
from urllib.request import Request,urlopen
import certifi

API="https://api.github.com/repos/tihmstar/partialZipBrowser/releases/latest"

def parse_build(data):
    tag=str(data.get("tag_name",""))
    if not re.fullmatch(r"[0-9]{1,8}",tag) or data.get("draft") or data.get("prerelease"):
        raise ValueError("未返回可识别的稳定 Build 版本")
    return int(tag)

def check_latest():
    request=Request(API,headers={"Accept":"application/vnd.github+json","User-Agent":"Nexora/1.0.3","Accept-Encoding":"identity"})
    with urlopen(request,timeout=15,context=ssl.create_default_context(cafile=certifi.where())) as response:
        data=response.read(1024*1024+1)
    if len(data)>1024*1024:raise ValueError("发布元数据超过限制")
    return parse_build(json.loads(data))
