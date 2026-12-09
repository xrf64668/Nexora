import io
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import tarfile
import tempfile
import threading
import unittest

from remote_archive import selected_remote_files
from tar_archive import download_tar, extract_tar, list_tar


def add_file(archive, name, content):
    member = tarfile.TarInfo(name)
    member.size = len(content)
    archive.addfile(member, io.BytesIO(content))


class TarArchiveTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.cancel = threading.Event()

    def fixture(self, mode):
        path = self.folder / "archive"
        with tarfile.open(path, mode) as archive:
            add_file(archive, "./assets/sub/test.bin", b"first")
            add_file(archive, "assets/sub/test.bin", b"later")
            add_file(archive, "assets/demo.txt", b"hello")
            add_file(archive, "../outside.txt", b"skip")
            symlink = tarfile.TarInfo("assets/link")
            symlink.type = tarfile.SYMTYPE
            symlink.linkname = "demo.txt"
            archive.addfile(symlink)
        return path

    def test_formats_and_selected_directories(self):
        for mode in ("w", "w:gz", "w:bz2", "w:xz"):
            with self.subTest(mode=mode):
                path = self.fixture(mode)
                output = self.folder / mode.replace(":", "-")
                output.mkdir()
                with path.open("rb") as stream:
                    rows, version = list_tar(stream, self.cancel)
                    self.assertEqual([row[0] for row in rows],
                                     ["assets/", "assets/sub/", "assets/sub/test.bin", "assets/demo.txt"])
                    names = selected_remote_files(rows, ["assets/sub/"])
                    self.assertEqual(names, ["assets/sub/test.bin"])
                    progress = []
                    reports = []
                    sizes = {name: size for name, size, _, _ in rows if name in names}
                    files, errors = extract_tar(stream, sizes, output, lambda *data: progress.append(data),
                                                self.cancel, preserve=True, expected_version=version,
                                                file_progress=reports.append)
                    self.assertFalse(errors)
                    self.assertEqual(Path(files[0]).read_bytes(), b"first")
                    self.assertEqual(Path(files[0]).relative_to(output.resolve()).as_posix(), "assets/sub/test.bin")
                    self.assertEqual(progress[-1], (1, 1, 5, 5))
                    self.assertEqual(reports[-1].status, "completed")
                    second, errors = extract_tar(stream, sizes, output, lambda *_: None, self.cancel, preserve=True)
                    self.assertFalse(errors)
                    self.assertEqual(Path(second[0]).name, "test (1).bin")
                    self.assertFalse((output / "assets/demo.txt").exists())
                    self.assertFalse((output / "outside.txt").exists())

    def test_cancel_removes_partial_file_and_source_change_requires_reparse(self):
        path = self.folder / "cancel.tar.gz"
        content = b"z" * (2 * 1024 * 1024)
        with tarfile.open(path, "w:gz") as archive:
            add_file(archive, "large.bin", content)
        with path.open("rb") as stream:
            _, version = list_tar(stream, self.cancel)
            def progress(_, __, done, total):
                if 0 < done < total:
                    self.cancel.set()
            written, failures = extract_tar(stream, {"large.bin": len(content)}, self.folder, progress,
                                            self.cancel, expected_version=version)
            self.assertTrue(self.cancel.is_set())
            self.assertEqual((written,failures), ([],[]))
            self.assertFalse((self.folder / "large.bin").exists())
        self.cancel.clear()
        with path.open("ab") as stream:
            stream.write(b"more")
        with path.open("rb") as stream, self.assertRaisesRegex(OSError, "请重新解析"):
            extract_tar(stream, {"large.bin": len(content)}, self.folder, lambda *_: None, self.cancel,
                        expected_version=version)

    def test_truncated_gzip_rejected_after_tar_end(self):
        path = self.fixture("w:gz")
        path.write_bytes(path.read_bytes()[:-6])
        with path.open("rb") as stream, self.assertRaises((EOFError, OSError, tarfile.ReadError)):
            list_tar(stream, self.cancel)

    def test_remote_cache_does_not_require_ranges(self):
        body = self.fixture("w:gz").read_bytes()
        requests = []
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_GET(self):
                requests.append(self.headers.get("Range"))
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            url = f"http://127.0.0.1:{server.server_port}/sample.tar.gz"
            try:
                progress = []
                with download_tar(url, lambda *args: progress.append(args), self.cancel) as cache:
                    rows, version = list_tar(cache, self.cancel)
                    self.assertTrue(any(row[0] == "assets/demo.txt" for row in rows))
                    files, errors = extract_tar(cache, {"assets/demo.txt": 5}, self.folder, lambda *_: None,
                                                self.cancel, expected_version=version)
                    self.assertFalse(errors)
                    self.assertEqual(Path(files[0]).read_bytes(), b"hello")
                self.assertEqual(progress[0], (0,len(body)))
                self.assertEqual(progress[-1], (len(body),len(body)))
                self.assertEqual(requests, [None])
            finally:
                server.shutdown()
                worker.join()
