"""Stage, replace, and restart a packaged Nexora installation."""

import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from app_update import cancel_check, package_matches
from nexora_version import VERSION
from runtime import InstanceLock, LogService

APP_ID = "com.nexora.app"
APPLY_FLAG = "--nexora-apply-update"
READY_FLAG = "--nexora-update-ready"
RESULT_FLAG = "--nexora-update-result"


@dataclass(frozen=True)
class InstallPlan:
    state: Path
    work: Path
    target: Path
    original: Path
    version: str
    pid: int
    original_id: str

    @property
    def staged(self):
        return self.work / ("new" + self.target.suffix)

    @property
    def backup(self):
        return self.work / ("previous" + self.target.suffix)

    @property
    def runner(self):
        return self.state / ("updater" + self.target.suffix)

    def save(self):
        (self.state / "plan.json").write_text(json.dumps(asdict(self), default=str), encoding="utf-8")


def installed_application(executable):
    path = Path(executable).resolve()
    if sys.platform == "darwin" and path.parent.name == "MacOS" and path.parent.parent.name == "Contents":
        return path.parent.parent.parent
    if sys.platform == "win32" and path.suffix.lower() == ".exe":
        return path
    raise ValueError("请从已安装的 Nexora 应用运行一键更新")


def native_executable(application):
    return application / "Contents" / "MacOS" / "Nexora" if application.suffix.lower() == ".app" else application


def file_identity(path):
    try:
        info = path.stat()
    except FileNotFoundError:
        return ""
    return f"{info.st_dev}:{info.st_ino}:{info.st_mtime_ns}:{info.st_size}"


def mac_bundle_check(bundle, *, verify_signature=False):
    with (bundle / "Contents" / "Info.plist").open("rb") as stream:
        info = plistlib.load(stream)
    if info.get("CFBundleIdentifier") != APP_ID or not native_executable(bundle).is_file():
        raise ValueError("应用包与 Nexora 不匹配")
    if verify_signature:
        subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(bundle)],
                       check=True, capture_output=True, timeout=45)


def copy_application(source, target):
    if source.suffix.lower() == ".app":
        subprocess.run(["/usr/bin/ditto", str(source), str(target)], check=True, capture_output=True, timeout=90)
    else:
        shutil.copy2(source, target)


def stage_mac_package(package, plan):
    mount = plan.state / "mount"
    mount.mkdir()
    subprocess.run(["/usr/bin/hdiutil", "attach", "-readonly", "-nobrowse", "-mountpoint",
                    str(mount), str(package)], check=True, capture_output=True, timeout=60)
    try:
        bundle = mount / "Nexora.app"
        mac_bundle_check(bundle)
        copy_application(bundle, plan.staged)
    finally:
        detached = subprocess.run(["/usr/bin/hdiutil", "detach", str(mount)], capture_output=True, timeout=30)
        if detached.returncode:
            subprocess.run(["/usr/bin/hdiutil", "detach", "-force", str(mount)],
                           check=True, capture_output=True, timeout=30)
        if mount.exists():
            mount.rmdir()
    mac_bundle_check(plan.staged, verify_signature=True)


def prepare_install(release, package, updates, cancel, *, executable=None):
    if executable is None:
        if not getattr(sys, "frozen", False):
            raise ValueError("请从已安装的 Nexora 应用运行一键更新")
        executable = sys.executable
    cancel_check(cancel)
    if not package_matches(Path(package), release, cancel):
        raise ValueError("更新包的 SHA-256 校验失败，请重新下载")

    original = installed_application(executable)
    target = original
    if sys.platform == "darwin":
        mac_bundle_check(original)
        if os.statvfs(original.parent).f_flag & os.ST_RDONLY:
            target = Path.home() / "Applications" / "Nexora.app"
            target.parent.mkdir(exist_ok=True)
        if target.is_symlink():
            raise ValueError("请从实际安装的 Nexora.app 运行一键更新")
        if target.exists():
            mac_bundle_check(target)

    updates = Path(updates).resolve()
    updates.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".nexora-update-", dir=target.parent))
    state = None
    try:
        state = Path(tempfile.mkdtemp(prefix="install-", dir=updates))
        plan = InstallPlan(state, work, target, original, release.version, os.getpid(), file_identity(target))
        if sys.platform == "darwin":
            stage_mac_package(Path(package), plan)
        else:
            shutil.copy2(package, plan.staged)
            if not package_matches(plan.staged, release, cancel):
                raise ValueError("安装暂存文件 SHA-256 校验失败")
        cancel_check(cancel)
        copy_application(original, plan.runner)
        cancel_check(cancel)
        plan.save()
        return plan
    except Exception:
        shutil.rmtree(work, ignore_errors=True)
        if state is not None and not (state / "mount").is_mount():
            shutil.rmtree(state, ignore_errors=True)
        raise


def load_plan(state):
    state = Path(state).resolve(strict=True)
    if not state.name.startswith("install-"):
        raise ValueError("无效的 Nexora 更新任务")
    values = json.loads((state / "plan.json").read_text(encoding="utf-8"))
    plan = InstallPlan(*(Path(values[key]) for key in ("state", "work", "target", "original")),
                       values["version"], int(values["pid"]), values["original_id"])
    if (plan.state != state or not plan.work.name.startswith(".nexora-update-")
            or plan.work.parent != plan.target.parent or plan.target.suffix.lower() not in (".app", ".exe")):
        raise ValueError("无效的 Nexora 安装路径")
    return plan


def start_application(application, *args):
    binary = native_executable(application)
    return subprocess.Popen(
        [str(binary), *map(str, args)], cwd=str(application.parent),
        env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"},
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=sys.platform != "win32",
    )


def start_installer(plan, cancel):
    process = None
    try:
        process = start_application(plan.runner, APPLY_FLAG, plan.state)
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            cancel_check(cancel)
            if (plan.state / "waiting").is_file():
                return
            if process.poll() is not None:
                error = result_message(plan.state) if (plan.state / "result.json").is_file() else ""
                raise OSError(error or "更新助手未启动")
            time.sleep(0.1)
        raise TimeoutError("更新助手启动超时")
    except Exception:
        stop_unready(process)
        shutil.rmtree(plan.work, ignore_errors=True)
        shutil.rmtree(plan.state, ignore_errors=True)
        raise


def wait_for_exit(pid, timeout=90):
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel.OpenProcess(0x00100000, False, pid)
        if not handle:
            if ctypes.get_last_error() == 87:
                return
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if kernel.WaitForSingleObject(handle, timeout * 1000) == 0:
                return
        finally:
            kernel.CloseHandle(handle)
    else:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            time.sleep(0.2)
    raise TimeoutError("等待 Nexora 安全退出超时")


def replace_path(source, target):
    deadline = time.monotonic() + 12
    while True:
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if sys.platform != "win32" or time.monotonic() >= deadline:
                raise
            time.sleep(0.25)


def wait_for_ready(process, plan, timeout=45):
    marker = plan.state / "ready"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if marker.is_file() and json.loads(marker.read_text(encoding="utf-8")).get("version") == plan.version:
            return
        if process.poll() is not None:
            raise OSError("新版 Nexora 未完成启动")
        time.sleep(0.2)
    raise TimeoutError("新版 Nexora 启动超时")


def stop_unready(process):
    if process is None or process.poll() is not None:
        return
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], timeout=10,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    else:
        process.terminate()
    try:
        process.wait(timeout=8)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def apply_staged_install(plan):
    """Keep the old installation until the new application acknowledges startup."""
    if file_identity(plan.target) != plan.original_id:
        raise OSError("安装位置已变化，请重新检查更新")
    had_original = bool(plan.original_id)
    if had_original:
        replace_path(plan.target, plan.backup)
    swapped = False
    process = None
    try:
        replace_path(plan.staged, plan.target)
        swapped = True
        process = start_application(plan.target, READY_FLAG, plan.state)
        wait_for_ready(process, plan)
    except Exception:
        stop_unready(process)
        if swapped:
            replace_path(plan.target, plan.staged)
        if had_original:
            replace_path(plan.backup, plan.target)
        raise


def write_result(state, message=""):
    temporary = state / "result.tmp"
    temporary.write_text(json.dumps({"error": message}, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, state / "result.json")


def run_installer(state):
    plan = load_plan(state)
    if Path(sys.executable).resolve() != native_executable(plan.runner).resolve():
        raise ValueError("更新助手与安装任务不匹配")
    lock = InstanceLock(plan.state.parent / "install.lock")
    if not lock.acquire():
        write_result(plan.state, "已有更新任务在运行")
        return 1
    log = LogService(plan.state.parent.parent, "update-install.log")
    try:
        log.info("应用更新：等待原进程退出，准备替换为 v%s", plan.version)
        (plan.state / "waiting").touch(exist_ok=False)
        wait_for_exit(plan.pid)
        try:
            apply_staged_install(plan)
        except Exception as exc:
            log.error("应用更新：安装或重启 v%s 失败（%s）：%s", plan.version, type(exc).__name__, exc)
            write_result(plan.state, str(exc))
            recover = plan.backup if plan.backup.exists() else plan.original
            if recover == plan.original and file_identity(plan.target) == plan.original_id:
                shutil.rmtree(plan.work, ignore_errors=True)
            start_application(recover, RESULT_FLAG, plan.state)
            log.info("应用更新：已请求重新打开原版本")
            return 1
        shutil.rmtree(plan.work, ignore_errors=True)
        write_result(plan.state)
        log.info("应用更新：v%s 安装完成，新版本已确认启动", plan.version)
        return 0
    except Exception as exc:
        log.error("应用更新：安装助手失败（%s）：%s", type(exc).__name__, exc)
        write_result(plan.state, str(exc))
        return 1
    finally:
        log.close()
        lock.release()


def acknowledge_startup(state):
    plan = load_plan(state)
    if VERSION != plan.version or installed_application(sys.executable) != plan.target:
        return
    temporary = plan.state / "ready.tmp"
    temporary.write_text(json.dumps({"version": VERSION, "pid": os.getpid()}), encoding="utf-8")
    os.replace(temporary, plan.state / "ready")


def startup_plan(flag, state):
    plan = load_plan(state)
    application = installed_application(sys.executable)
    allowed = (plan.target,) if flag == READY_FLAG else (plan.original, plan.backup)
    if application not in allowed:
        raise ValueError("当前应用与更新任务不匹配")
    return plan


def cleanup_installers(updates):
    for state in Path(updates).glob("install-*"):
        if state.is_symlink() or not (state / "result.json").is_file():
            continue
        for path in (state / "updater.app", state / "updater.exe"):
            if path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
            elif path.is_file():
                try:
                    path.unlink()
                except OSError:
                    pass


def result_message(state):
    plan = load_plan(state)
    result = json.loads((plan.state / "result.json").read_text(encoding="utf-8"))
    return result.get("error", "")
