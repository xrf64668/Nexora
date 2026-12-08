import hashlib
import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import app_install
from app_update import AppRelease
from nexora_version import VERSION
from runtime import tail


class AppInstallTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        target = self.root / "Nexora.exe"
        target.write_bytes(b"old")
        work = self.root / ".nexora-update-test"
        work.mkdir()
        state = self.root / "install-test"
        state.mkdir()
        self.plan = app_install.InstallPlan(state, work, target, target, "9.0.1", 123,
                                            app_install.file_identity(target))
        self.plan.staged.write_bytes(b"new")

    def test_swaps_and_keeps_backup_until_startup_is_confirmed(self):
        plan = self.plan
        plan.save()
        self.assertEqual(app_install.load_plan(plan.state), plan)

        def ready(process, used_plan):
            self.assertEqual(used_plan, plan)
            self.assertEqual(plan.target.read_bytes(), b"new")
            self.assertEqual(plan.backup.read_bytes(), b"old")

        with patch("app_install.start_application") as start, patch("app_install.wait_for_ready", side_effect=ready):
            app_install.apply_staged_install(plan)
        start.assert_called_once_with(plan.target, app_install.READY_FLAG, plan.state)
        self.assertEqual(plan.target.read_bytes(), b"new")

    def test_failed_restart_restores_old_installation(self):
        plan = self.plan
        with patch("app_install.start_application"), patch("app_install.stop_unready") as stop, \
                patch("app_install.wait_for_ready", side_effect=OSError("test startup failure")):
            with self.assertRaisesRegex(OSError, "test startup failure"):
                app_install.apply_staged_install(plan)
        stop.assert_called_once()
        self.assertEqual(plan.target.read_bytes(), b"old")
        self.assertEqual(plan.staged.read_bytes(), b"new")
        self.assertFalse(plan.backup.exists())

    def test_failed_install_swap_restores_target_without_launch(self):
        plan = self.plan
        replace = app_install.replace_path

        def fail_replacement(source, target):
            if source == plan.staged:
                raise PermissionError("test locked file")
            replace(source, target)

        with patch("app_install.replace_path", side_effect=fail_replacement), patch("app_install.start_application") as start:
            with self.assertRaisesRegex(PermissionError, "test locked file"):
                app_install.apply_staged_install(plan)
        start.assert_not_called()
        self.assertEqual(plan.target.read_bytes(), b"old")
        self.assertEqual(plan.staged.read_bytes(), b"new")

    def test_rejects_installation_changed_since_preparation(self):
        self.plan.target.write_bytes(b"externally replaced")
        with self.assertRaisesRegex(OSError, "安装位置已变化"):
            app_install.apply_staged_install(self.plan)
        self.assertEqual(self.plan.target.read_bytes(), b"externally replaced")

    def test_prepare_verified_windows_package_uses_same_volume_and_leaves_target(self):
        package = self.root / "Nexora-9.0.1-Windows-x64.exe"
        content = b"verified new installer"
        package.write_bytes(content)
        release = AppRelease("9.0.1", package.name, len(content), hashlib.sha256(content).hexdigest())
        with patch("app_install.sys.platform", "win32"):
            prepared = app_install.prepare_install(release, package, self.root / "updates",
                                                   threading.Event(), executable=self.plan.target)
            self.assertEqual(prepared.work.parent, self.plan.target.parent)
            self.assertEqual(prepared.staged.read_bytes(), content)
            self.assertEqual(prepared.runner.read_bytes(), b"old")
            self.assertEqual(prepared.target.read_bytes(), b"old")
            package.write_bytes(b"unverified")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                app_install.prepare_install(release, package, self.root / "updates",
                                            threading.Event(), executable=self.plan.target)

    def test_handoff_waits_until_helper_is_ready(self):
        plan = self.plan

        def start(*_):
            (plan.state / "waiting").touch()

        with patch("app_install.start_application", side_effect=start) as start:
            app_install.start_installer(plan, threading.Event())
        start.assert_called_once_with(plan.runner, app_install.APPLY_FLAG, plan.state)


def close_test_window(pid):
    import ctypes
    from ctypes import wintypes

    user = ctypes.WinDLL("user32", use_last_error=True)
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user.EnumWindows.argtypes = (callback_type, wintypes.LPARAM)
    user.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    user.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

    @callback_type
    def close(handle, _):
        owner = wintypes.DWORD()
        user.GetWindowThreadProcessId(handle, ctypes.byref(owner))
        if owner.value == pid:
            user.PostMessageW(handle, 0x0010, 0, 0)
        return True

    user.EnumWindows(close, 0)


def verify_windows_installer(executable):
    with tempfile.TemporaryDirectory(prefix="nexora-install-test-") as folder:
        root = Path(folder).resolve()
        target = root / f"{root.name}.exe"
        app_install.copy_application(executable, target)
        with executable.open("rb") as stream:
            checksum = hashlib.file_digest(stream, "sha256").hexdigest()
        release = AppRelease(VERSION, executable.name, executable.stat().st_size, checksum)
        cancel = threading.Event()
        parent = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        new_pid = None
        plan = None
        try:
            plan = app_install.prepare_install(release, executable, root / "data" / "updates", cancel,
                                               executable=target)
            plan = replace(plan, pid=parent.pid)
            plan.save()
            app_install.start_installer(plan, cancel)
            assert app_install.file_identity(target) == plan.original_id
            parent.terminate()
            parent.wait(timeout=10)
            result = plan.state / "result.json"
            deadline = time.monotonic() + 75
            while not result.is_file() and time.monotonic() < deadline:
                time.sleep(0.2)
            if (plan.state / "ready").is_file():
                ready = json.loads((plan.state / "ready").read_text(encoding="utf-8"))
                new_pid = ready["pid"]
            assert result.is_file() and not app_install.result_message(plan.state), "Native installer failed or timed out"
            assert new_pid and ready["version"] == VERSION
            assert app_install.file_identity(target) != plan.original_id and not plan.backup.exists()
            log_file = root / "data" / "logs" / "update-install.log"
            completed = f"v{VERSION} 安装完成，新版本已确认启动"
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and completed not in tail(log_file):
                time.sleep(0.1)
            assert completed in tail(log_file), "Native installer did not log completion"
            print(f"Verified native Windows replacement and restart for Nexora {VERSION}")
        finally:
            if parent.poll() is None:
                parent.terminate()
                parent.wait(timeout=10)
            if new_pid:
                close_test_window(new_pid)
                try:
                    app_install.wait_for_exit(new_pid, timeout=20)
                except TimeoutError:
                    new_pid = None
            if new_pid is None:
                subprocess.run(["taskkill", "/IM", target.name, "/T", "/F"], check=False,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            # The one-file bootloader can still hold the EXE after the GUI process exits.
            binaries = (target, plan.runner) if plan is not None else (target,)
            for binary in binaries:
                deadline = time.monotonic() + 15
                while True:
                    try:
                        binary.unlink(missing_ok=True)
                        break
                    except PermissionError:
                        if time.monotonic() >= deadline:
                            raise
                        time.sleep(0.25)


if __name__ == "__main__":
    if sys.platform == "win32" and len(sys.argv) == 2:
        verify_windows_installer(Path(sys.argv[1]).resolve(strict=True))
    else:
        unittest.main()
