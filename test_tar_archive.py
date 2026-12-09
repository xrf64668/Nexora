import io
import gzip
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import tarfile
import tempfile
import threading
import unittest

from remote_archive import selected_remote_files
from tar_archive import extract_tar, list_tar, preview_remote_tar, remote_tar_response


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

    def test_remote_preview_and_extract_stop_before_the_tail(self):
        data = io.BytesIO()
        with gzip.GzipFile(fileobj=data, mode="wb") as compressed:
            with tarfile.open(fileobj=compressed, mode="w") as archive:
                add_file(archive, "./assets/demo.txt", b"hello")
                add_file(archive, "other.bin", os.urandom(512 * 1024))
                compressed.flush()
                split = data.tell()
                add_file(archive, "tail.bin", os.urandom(512 * 1024))
        body = data.getvalue()
        requests = []
        release = threading.Event()
        etag = ['"version-1"']
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_GET(self):
                requests.append(self.headers.get("Range"))
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("ETag", etag[0])
                self.end_headers()
                try:
                    self.wfile.write(body[:split])
                    self.wfile.flush()
                    # A tool that waits for the whole package before displaying or extracting
                    # the first entry cannot complete this fixture.
                    release.wait(8)
                except (BrokenPipeError, ConnectionResetError):
                    pass
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            url = f"http://127.0.0.1:{server.server_port}/sample.tar.gz"
            try:
                opened = []
                rows = []
                progress = []
                def received(batch):
                    rows.extend(batch)
                    if any(row[0] == "assets/demo.txt" for row in batch):
                        self.cancel.set()
                with self.assertRaises(InterruptedError):
                    preview_remote_tar(url, self.cancel, opened.append, received,
                                       lambda *counts: progress.append(counts))
                self.assertEqual([row[0] for row in rows], ["assets/", "assets/demo.txt"])
                self.assertEqual(opened, [(len(body),etag[0],None)])
                self.assertLess(progress[-1][0], len(body))
                self.assertFalse(list(self.folder.iterdir()))
                self.cancel.clear()
                with remote_tar_response(url, self.cancel, expected_version=opened[0]) as (stream,_):
                    files, errors = extract_tar(stream, {"assets/demo.txt": 5}, self.folder,
                                                lambda *_: None, self.cancel)
                    self.assertFalse(errors)
                    self.assertEqual(Path(files[0]).read_bytes(), b"hello")
                self.assertEqual([path.name for path in self.folder.iterdir()], ["demo.txt"])
                self.assertEqual(requests, [None,None])
                etag[0] = '"version-2"'
                with self.assertRaisesRegex(OSError,"请重新预览"), remote_tar_response(
                    url, self.cancel, expected_version=opened[0]
                ):
                    self.fail("A changed archive should not be opened for extraction")
            finally:
                release.set()
                server.shutdown()
                worker.join()
