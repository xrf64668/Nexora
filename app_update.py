"""Check and download official Nexora releases for the running platform."""

import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener

from nexora_version import VERSION
from updater import read_complete, read_encoded, ssl_context, version_tuple

REPOSITORY = "xrf64668/Nexora"
LATEST = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
RELEASES = f"https://github.com/{REPOSITORY}/releases"
ASSET_HOSTS = frozenset({
    "github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com",
    "github-releases.githubusercontent.com",
})
TARGETS = {
    ("darwin", "arm64"): ("macOS-arm64", "dmg"),
    ("darwin", "x86_64"): ("macOS-x86_64", "dmg"),
    ("win32", "amd64"): ("Windows-x64", "exe"),
    ("win32", "x86_64"): ("Windows-x64", "exe"),
}


@dataclass(frozen=True)
class AppRelease:
    version: str
    filename: str
    size: int
    sha256: str

    @property
    def url(self):
        return asset_url(self.version, self.filename)


def asset_url(version, filename):
    return f"{RELEASES}/download/nexora-v{version}/{filename}"


def cancel_check(cancel):
    if cancel is not None and cancel.is_set():
        raise InterruptedError("应用更新已取消")


class ReleaseRedirect(HTTPRedirectHandler):
    def __init__(self, hosts):
        self.hosts = hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if target.scheme != "https" or target.netloc.lower() not in self.hosts:
            raise ValueError("更新请求被重定向到非 GitHub 地址")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def system_curl():
    if sys.platform == "darwin":
        executable = Path("/usr/bin/curl")
    elif sys.platform == "win32" and os.environ.get("SystemRoot"):
        executable = Path(os.environ["SystemRoot"]) / "System32" / "curl.exe"
    else:
        return None
    return executable if executable.is_file() else None


@contextmanager
def curl_stream(curl, url, metadata):
    # Use the OS HTTPS stack when available. Disable user cURL config for update requests.
    args = [str(curl), "--disable", "--fail", "--silent", "--proto", "=https",
            "--user-agent", f"Nexora/{VERSION}", "--connect-timeout", "12",
            "--speed-limit", "1", "--speed-time", "20"]
    if metadata:
        args += ["--max-time", "15", "--header", "Accept: application/vnd.github+json"]
    else:
        args += ["--location", "--proto-redir", "=https", "--max-redirs", "5"]
    with subprocess.Popen([*args, url], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as process:
        try:
            yield process.stdout
            if process.wait():
                raise OSError("无法从 GitHub 读取更新文件")
        finally:
            if process.poll() is None:
                process.terminate()


@contextmanager
def open_release_url(url, *, metadata=False):
    curl = system_curl()
    if curl is not None:
        with curl_stream(curl, url, metadata) as stream:
            yield stream
        return
    hosts = {"api.github.com"} if metadata else ASSET_HOSTS
    opener = build_opener(HTTPSHandler(context=ssl_context()), ReleaseRedirect(hosts))
    headers = {"User-Agent": f"Nexora/{VERSION}", "Accept-Encoding": "identity"}
    if metadata:
        headers["Accept"] = "application/vnd.github+json"
    request = Request(url, headers=headers)
    try:
        response = opener.open(request, timeout=15)
    except HTTPError as exc:
        if exc.code < 500:
            raise
        exc.close()
        response = opener.open(request, timeout=15)
    except (ConnectionError, TimeoutError, URLError):
        response = opener.open(request, timeout=15)
    with response:
        yield response


def release_version(tag):
    match = re.fullmatch(r"nexora-v(\d+\.\d+\.\d+)", tag) if isinstance(tag, str) else None
    if match is None:
        raise ValueError("无法识别 Nexora 发布版本")
    return match.group(1)


def installer_name(version, target):
    platform_name, extension = target
    return f"Nexora-{version}-{platform_name}.{extension}"


def release_checksum(version, filename, cancel):
    cancel_check(cancel)
    with open_release_url(asset_url(version, filename + ".sha256")) as response:
        checksum = read_complete(response, 1024).decode("ascii").strip()
    match = re.fullmatch(r"([0-9a-fA-F]{64})[ \t]+\*?" + re.escape(filename), checksum)
    if match is None:
        raise ValueError("安装包的 SHA-256 校验文件无效")
    return match.group(1).lower()


def check_for_update(installed=VERSION, *, system=None, machine=None, cancel=None):
    """Return the newer stable release's verified metadata, or None."""
    target = TARGETS.get((system or sys.platform, (machine or platform.machine()).lower()))
    if target is None:
        raise ValueError("当前平台没有可用的 Nexora 安装包")
    cancel_check(cancel)
    with open_release_url(LATEST, metadata=True) as response:
        release = json.loads(read_encoded(response))
    cancel_check(cancel)
    if not isinstance(release, dict) or release.get("draft") or release.get("prerelease"):
        raise ValueError("未找到 Nexora 稳定版发布")
    version = release_version(release.get("tag_name"))
    if version_tuple(version) <= version_tuple(installed):
        return None
    filename = installer_name(version, target)
    rows = release.get("assets")
    if not isinstance(rows, list):
        raise ValueError("Nexora 发布信息缺少安装包")
    assets = {row.get("name"): row for row in rows if isinstance(row, dict) and
              isinstance(row.get("name"), str) and row.get("state") == "uploaded"}
    installer = assets.get(filename)
    size = installer.get("size") if installer else None
    if type(size) is not int or size <= 0:
        raise ValueError("该版本缺少当前平台的安装包")

    digest = str(installer.get("digest", "")).removeprefix("sha256:")
    if not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
        if filename + ".sha256" not in assets:
            raise ValueError("发布缺少安装包的 SHA-256 校验值")
        digest = release_checksum(version, filename, cancel)
    return AppRelease(version, filename, size, digest.lower())


def package_matches(path, release, cancel):
    if path.is_symlink() or not path.is_file() or path.stat().st_size != release.size:
        return False
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            cancel_check(cancel)
            digest.update(chunk)
    return digest.hexdigest() == release.sha256


def download_update(release, directory, progress, cancel):
    """Download into a temporary file and expose it only after verification."""
    cancel_check(cancel)
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / release.filename
    if package_matches(destination, release, cancel):
        progress(release.size, release.size)
        return destination

    temp_path = None
    try:
        digest = hashlib.sha256()
        received = 0
        with (open_release_url(release.url) as response,
              tempfile.NamedTemporaryFile(prefix=release.filename + ".", suffix=".part",
                                          dir=directory, delete=False) as stream):
            temp_path = Path(stream.name)
            while True:
                cancel_check(cancel)
                chunk = response.read1(256 * 1024)
                if not chunk:
                    break
                received += len(chunk)
                if received > release.size:
                    raise ValueError("更新包大小超出发布记录")
                digest.update(chunk)
                stream.write(chunk)
                progress(received, release.size)
        if received != release.size or digest.hexdigest() != release.sha256:
            raise ValueError("更新包大小或 SHA-256 校验失败")
        cancel_check(cancel)
        os.replace(temp_path, destination)
        return destination
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
