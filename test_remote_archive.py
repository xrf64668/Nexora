import io
import hashlib
import re
import stat
import tempfile
import threading
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from archive_reader import list_archive, list_remote_archive
from remote_archive import download_remote_files, selected_remote_files


class RemoteArchiveTests(unittest.TestCase):
    def serve_zip(self, payload, run, etag=lambda: '"fixed"'):
        ranges=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_GET(self):
                match=re.fullmatch(r"bytes=(\d+)-(\d+)",self.headers.get("Range",""))
                if not match:self.send_error(400);return
                start,end=map(int,match.groups());ranges.append((start,end))
                if start> end or end>=len(payload):self.send_error(416);return
                self.send_response(206)
                self.send_header("Content-Range",f"bytes {start}-{end}/{len(payload)}")
                self.send_header("Content-Length",str(end-start+1))
                self.send_header("ETag",etag())
                self.end_headers()
                self.wfile.write(payload[start:end+1])
        with ThreadingHTTPServer(("127.0.0.1",0),Handler) as server:
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:run(f"http://127.0.0.1:{server.server_port}/remote.zip",ranges)
            finally:server.shutdown();thread.join()

    def test_selective_multi_file_download_and_collision(self):
        buffer=io.BytesIO()
        with zipfile.ZipFile(buffer,"w") as archive:
            archive.writestr("BuildManifest.plist",b"manifest",compress_type=zipfile.ZIP_DEFLATED)
            archive.writestr("firmware/",b"")
            archive.writestr("firmware/diags.img4",b"diagnostic",compress_type=zipfile.ZIP_DEFLATED)
            archive.writestr("firmware/../escape.img4",b"unsafe")
            archive.writestr("not-selected.bin",bytes(range(256))*16384)
            skipped_start=archive.getinfo("not-selected.bin").header_offset
            skipped_end=buffer.tell()
            compressed_sizes={name:archive.getinfo(name).compress_size
                              for name in ("BuildManifest.plist","firmware/diags.img4")}
        payload=buffer.getvalue()
        with tempfile.TemporaryDirectory() as folder:
            out=Path(folder);(out/"BuildManifest.plist").write_bytes(b"old")
            def run(url,ranges):
                entries=list_archive(url,True)
                names=selected_remote_files(entries,["BuildManifest.plist","firmware/"])
                self.assertEqual(names,["BuildManifest.plist","firmware/diags.img4"])
                progress=[]
                file_updates=[]
                ok,failed=download_remote_files(url,names,out,lambda *v:progress.append(v),threading.Event(),
                                                preserve=True,file_progress=file_updates.append)
                self.assertEqual((len(ok),failed),(2,[]))
                self.assertEqual((out/"BuildManifest.plist").read_bytes(),b"old")
                self.assertEqual((out/"BuildManifest (1).plist").read_bytes(),b"manifest")
                self.assertEqual((out/"firmware/diags.img4").read_bytes(),b"diagnostic")
                self.assertFalse((out/"not-selected.bin").exists())
                self.assertFalse((out/"firmware/escape.img4").exists())
                self.assertEqual(progress[-1],(2,2,18,18))
                self.assertEqual([(p.name,p.downloaded,p.size) for p in file_updates if p.status=="completed"],
                                 [(name,compressed_sizes[name],compressed_sizes[name]) for name in names])
                self.assertEqual([(p.name,p.downloaded) for p in file_updates if p.downloaded==0],
                                 [("BuildManifest.plist",0),("firmware/diags.img4",0)])
                self.assertFalse(any(start < skipped_end and end >= skipped_start for start,end in ranges))
            self.serve_zip(payload,run)

    def test_unsafe_members_and_cancelled_partial_file(self):
        buffer=io.BytesIO()
        with zipfile.ZipFile(buffer,"w") as archive:
            archive.writestr("../escape.bin",b"escape")
            link=zipfile.ZipInfo("link.bin");link.create_system=3
            link.external_attr=(stat.S_IFLNK|0o777)<<16
            archive.writestr(link,b"target")
            archive.writestr("large.bin",bytes(range(256))*8192)
            archive.writestr("later.txt",b"later")
        with tempfile.TemporaryDirectory() as folder:
            out=Path(folder)/"output";out.mkdir();cancel=threading.Event()
            def run(url,ranges):
                file_updates=[]
                def progress(n,total,done,size):
                    if done>=1024*1024:cancel.set()
                ok,failed=download_remote_files(url,["../escape.bin","link.bin","large.bin","later.txt"],out,
                                                progress,cancel,file_progress=file_updates.append)
                self.assertEqual(ok,[])
                self.assertEqual([name for name,_ in failed],["../escape.bin","link.bin"])
                self.assertFalse((out/"large.bin").exists())
                self.assertFalse((out/"later.txt").exists())
                self.assertFalse((Path(folder)/"escape.bin").exists())
                states=[(p.name,p.status) for p in file_updates if p.status!="downloading"]
                self.assertEqual(states,[("../escape.bin","failed"),("link.bin","failed"),("large.bin","cancelled")])
            self.serve_zip(buffer.getvalue(),run)

    def test_crc_failure_removes_incomplete_output(self):
        buffer=io.BytesIO()
        with zipfile.ZipFile(buffer,"w") as archive:
            archive.writestr("broken.bin",b"unique-checksum-payload")
        payload=buffer.getvalue().replace(b"unique-checksum-payload",b"Xnique-checksum-payload")
        with tempfile.TemporaryDirectory() as folder:
            def run(url,ranges):
                ok,failed=download_remote_files(url,["broken.bin"],folder,lambda *v:None,threading.Event())
                self.assertEqual(ok,[])
                self.assertEqual(len(failed),1)
                self.assertIn("CRC",failed[0][1])
                self.assertFalse((Path(folder)/"broken.bin").exists())
            self.serve_zip(payload,run)

    def test_large_member_uses_few_ranges_without_fetching_neighbor(self):
        wanted=bytes(range(256))*32768
        unwanted=b"x"*(8*1024*1024)
        buffer=io.BytesIO()
        with zipfile.ZipFile(buffer,"w",compression=zipfile.ZIP_STORED) as archive:
            archive.writestr("selected.img4",wanted)
            archive.writestr("unselected.bin",unwanted)
        payload=buffer.getvalue()
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            unselected=archive.getinfo("unselected.bin")
            # Ignore the small read at the end that discovers the ZIP index.
            neighbor_middle=unselected.header_offset+1024*1024
        with tempfile.TemporaryDirectory() as folder:
            def run(url,ranges):
                names=selected_remote_files(list_archive(url,True),["selected.img4"])
                ranges.clear()
                file_updates=[]
                ok,failed=download_remote_files(url,names,folder,lambda *v:None,threading.Event(),
                                                file_progress=file_updates.append)
                self.assertEqual((len(ok),failed),(1,[]))
                self.assertEqual(hashlib.sha256(Path(ok[0]).read_bytes()).digest(),hashlib.sha256(wanted).digest())
                self.assertFalse((Path(folder)/"unselected.bin").exists())
                self.assertLess(len(ranges),12)
                self.assertFalse(any(start<=neighbor_middle<=end for start,end in ranges))
                self.assertTrue(any(0 < p.downloaded < p.size for p in file_updates))
                downloaded=[p.downloaded for p in file_updates]
                self.assertEqual(downloaded,sorted(downloaded))
                self.assertEqual(file_updates[-1].status,"completed")
            self.serve_zip(payload,run)

    def test_download_rejects_changed_archive_after_listing(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("firmware/diags.img4", b"diagnostic")
        etag = '"original"'
        with tempfile.TemporaryDirectory() as folder:
            def run(url, ranges):
                nonlocal etag
                entries, version = list_remote_archive(url)
                names = selected_remote_files(entries, ["firmware/diags.img4"])
                etag = '"changed"'
                with self.assertRaisesRegex(OSError, "远程文件已变化"):
                    download_remote_files(url, names, folder, lambda *v: None, threading.Event(),
                                          expected_version=version)
                self.assertEqual(list(Path(folder).iterdir()), [])
            self.serve_zip(buffer.getvalue(), run, lambda: etag)
