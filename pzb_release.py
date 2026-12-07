"""Read only official pzb release metadata via verified HTTPS."""
import json
import re
import time
from urllib.parse import urlsplit,urljoin,unquote
from urllib.request import Request,urlopen,build_opener,HTTPSHandler
from urllib.error import HTTPError
from nexora_version import VERSION
from updater import NoRedirect, ssl_context, read_encoded

API="https://api.github.com/repos/tihmstar/partialZipBrowser/releases/latest"
LATEST_PAGE="https://github.com/tihmstar/partialZipBrowser/releases/latest"
PREFIX="/tihmstar/partialZipBrowser/releases/tag/"
UA=f"Nexora/{VERSION}"

def parse_build(data):
    if not isinstance(data,dict):raise ValueError("发布元数据无效")
    tag=str(data.get("tag_name",""))
    if not re.fullmatch(r"[0-9]{1,8}",tag) or data.get("draft") or data.get("prerelease"):
        raise ValueError("未返回可识别的稳定 Build 版本")
    return int(tag)

def parse_location(location):
    dest=urlsplit(urljoin(LATEST_PAGE,location))
    if dest.scheme!="https" or dest.netloc.lower()!="github.com" or not dest.path.startswith(PREFIX):
        raise ValueError("发布页返回了非官方地址")
    return parse_build({"tag_name":unquote(dest.path[len(PREFIX):])})

def redirect_build(context):
    opener=build_opener(HTTPSHandler(context=context),NoRedirect())
    req=Request(LATEST_PAGE,headers={"User-Agent":UA,"Accept":"text/html"})
    try:
        with opener.open(req,timeout=7) as response:location=response.headers.get("Location") or response.geturl()
    except HTTPError as exc:
        if exc.code not in (301,302,303,307,308):raise
        location=exc.headers.get("Location");exc.close()
    if not location:raise ValueError("缺少发布重定向")
    return parse_location(location)

def api_build(context,compressed):
    req=Request(API,headers={"Accept":"application/vnd.github+json","User-Agent":UA,"Accept-Encoding":"gzip" if compressed else "identity"})
    with urlopen(req,timeout=9,context=context) as response:
        dest=urlsplit(response.geturl())
        if dest.scheme!="https" or dest.netloc.lower()!="api.github.com":raise ValueError("非官方 API 地址")
        data=read_encoded(response,4*1024*1024)
    return parse_build(json.loads(data))

def check_latest():
    context=ssl_context();errors=[]
    for name,method in (("发布重定向",lambda:redirect_build(context)),("压缩 API",lambda:api_build(context,True)),("API 重试",lambda:api_build(context,False))):
        try:
            if name=="API 重试":time.sleep(.6)
            return method()
        except Exception as error:
            errors.append(f"{name}: {type(error).__name__}: {error}")
    raise RuntimeError("无法获取上游版本：\n"+"\n".join(errors))
