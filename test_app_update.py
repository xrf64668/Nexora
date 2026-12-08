import hashlib
import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request

from app_update import AppRelease, LATEST, ReleaseRedirect, check_for_update, download_update


PAYLOAD = b"nexora installer test data"
DIGEST = hashlib.sha256(PAYLOAD).hexdigest()


class Reply(io.BytesIO):
    headers = {}


def release_payload(version="1.0.20", digest="sha256:" + DIGEST):
    names = [
        f"Nexora-{version}-macOS-arm64.dmg",
        f"Nexora-{version}-macOS-x86_64.dmg",
        f"Nexora-{version}-Windows-x64.exe",
    ]
    assets = [{"name": name, "state": "uploaded", "size": len(PAYLOAD), "digest": digest} for name in names]
    assets.extend({"name": name + ".sha256", "state": "uploaded", "size": 100} for name in names)
    return {"tag_name": f"nexora-v{version}", "draft": False, "prerelease": False, "assets": assets}


class AppUpdateTests(unittest.TestCase):
    @patch("app_update.open_release_url")
    def test_selects_installer_and_compares_versions_numerically(self, url):
        data = json.dumps(release_payload()).encode()
        targets = [
            ("darwin", "arm64", "macOS-arm64.dmg"),
            ("darwin", "x86_64", "macOS-x86_64.dmg"),
            ("win32", "AMD64", "Windows-x64.exe"),
        ]
        for system, machine, suffix in targets:
            with self.subTest(machine=machine, system=system):
                url.return_value = Reply(data)
                result = check_for_update("1.0.9", system=system, machine=machine)
                self.assertEqual(result, AppRelease("1.0.20", f"Nexora-1.0.20-{suffix}", len(PAYLOAD), DIGEST))
                url.assert_called_with(LATEST, metadata=True)
        for installed in ("1.0.20", "1.0.21", "1.1.0"):
            url.return_value = Reply(data)
            self.assertIsNone(check_for_update(installed, system="darwin", machine="arm64"))

    @patch("app_update.open_release_url")
    def test_blocks_invalid_release_or_missing_platform(self, url):
        for data in (
            {**release_payload(), "prerelease": True},
            {**release_payload(), "tag_name": "test-v99.0.0"},
            {**release_payload(), "assets": []},
        ):
            url.return_value = Reply(json.dumps(data).encode())
            with self.assertRaises(ValueError):
                check_for_update("1.0.13", system="win32", machine="AMD64")

    @patch("app_update.open_release_url")
    def test_checksum_sidecar_must_name_the_selected_installer(self, url):
        filename = "Nexora-1.0.20-Windows-x64.exe"
        data = json.dumps(release_payload(digest=None)).encode()
        url.side_effect = [Reply(data), Reply(f"{DIGEST}  {filename}\n".encode())]
        self.assertEqual(check_for_update("1.0.13", system="win32", machine="AMD64").sha256, DIGEST)
        url.side_effect = [Reply(data), Reply(f"{DIGEST}  different.exe\n".encode())]
        with self.assertRaisesRegex(ValueError, "校验文件无效"):
            check_for_update("1.0.13", system="win32", machine="AMD64")

    def test_redirect_accepts_only_https_on_expected_host(self):
        handler = ReleaseRedirect({"release-assets.githubusercontent.com"})
        request = Request("https://github.com/xrf64668/Nexora/releases")
        allowed = "https://release-assets.githubusercontent.com/file"
        self.assertEqual(handler.redirect_request(request, None, 302, "", {}, allowed).full_url, allowed)
        for url in ("http://release-assets.githubusercontent.com/file", "https://example.com/file"):
            with self.assertRaises(ValueError):
                handler.redirect_request(request, None, 302, "", {}, url)

    @patch("app_update.open_release_url")
    def test_download_verifies_and_reuses_complete_installer(self, url):
        release = AppRelease("1.0.20", "Nexora-1.0.20-macOS-arm64.dmg", len(PAYLOAD), DIGEST)
        url.return_value = Reply(PAYLOAD)
        progress = []
        cancel = threading.Event()
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            target = download_update(release, directory, lambda *values: progress.append(values), cancel)
            self.assertEqual(target.read_bytes(), PAYLOAD)
            self.assertEqual(progress[-1], (release.size, release.size))
            self.assertEqual(list(directory.iterdir()), [target])
            url.reset_mock()
            self.assertEqual(download_update(release, directory, lambda *_: None, cancel), target)
            url.assert_not_called()

    @patch("app_update.open_release_url")
    def test_corrupt_or_cancelled_download_preserves_existing_file(self, url):
        release = AppRelease("1.0.20", "Nexora-1.0.20-Windows-x64.exe", len(PAYLOAD), DIGEST)
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            target = directory / release.filename
            target.write_bytes(b"old package")
            for body in (PAYLOAD[:-1], b"x" * len(PAYLOAD), PAYLOAD + b"!"):
                url.return_value = Reply(body)
                with self.assertRaises(ValueError):
                    download_update(release, directory, lambda *_: None, threading.Event())
                self.assertEqual(list(directory.iterdir()), [target])
                self.assertEqual(target.read_bytes(), b"old package")
            cancel = threading.Event()
            url.return_value = Reply(PAYLOAD)
            with self.assertRaises(InterruptedError):
                download_update(release, directory, lambda *_: cancel.set(), cancel)
            self.assertEqual(list(directory.iterdir()), [target])
            self.assertEqual(target.read_bytes(), b"old package")
