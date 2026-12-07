import io
import re
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from archive_reader import list_archive, filter_entries, RangeReader, NoAuthRedirect

class ArchiveTests(unittest.TestCase):
    def test_local_and_remote(self):
        data=io.BytesIO()
        with zipfile.ZipFile(data,"w",zipfile.ZIP_DEFLATED) as z:
            z.writestr("docs/Readme.txt",b"hello")
            z.writestr("data/sample.csv",b"a,b")
        payload=data.getvalue()
        requests=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_GET(self):
                requests.append(self.headers.get("Range"))
                if self.path=="/no-range":
                    self.send_response(200);self.end_headers();return
                m=re.fullmatch(r"bytes=(\d+)-(\d+)",self.headers.get("Range",""))
                if not m:self.send_error(400);return
                start,end=map(int,m.groups())
                self.send_response(206);self.send_header("Content-Range",f"bytes {start}-{end}/{len(payload)}")
                self.send_header("Content-Length",str(end-start+1));self.send_header("ETag",'"test"');self.end_headers()
                self.wfile.write(payload[start:end+1])
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"sample.zip";path.write_bytes(payload)
            entries=list_archive(str(path),False)
            self.assertEqual(len(entries),2)
            self.assertEqual(filter_entries(entries,"README")[0][0],"docs/Readme.txt")
            self.assertEqual(len(filter_entries(entries,r"\.csv$",True)),1)
            with ThreadingHTTPServer(("127.0.0.1",0),Handler) as server:
                thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
                try:
                    url=f"http://127.0.0.1:{server.server_port}"
                    self.assertEqual(list_archive(url+"/archive.zip",True),entries)
                    self.assertTrue(all(requests))
                    with self.assertRaises(OSError):list_archive(url+"/no-range",True)
                finally:server.shutdown();thread.join()

    def test_auth_rejects_http(self):
        with self.assertRaises(ValueError):
            RangeReader("http://example.invalid/archive.zip",credentials=("user","password"))
    def test_authenticated_redirect_rejected(self):
        from urllib.request import Request
        from urllib.error import HTTPError
        with self.assertRaises(HTTPError):
            NoAuthRedirect().redirect_request(Request("https://example.invalid/a"),None,302,"Found",{},"https://other.invalid/b")
