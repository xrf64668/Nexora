import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from local_documents import document_name, extract_documents, selected_documents

class DocumentTests(unittest.TestCase):
    def test_names(self):
        self.assertEqual(document_name("docs/example.txt"),"example.txt")
        for name in ("../x.txt","/x.txt","a\\b.txt","firmware.bin","x.im4p","CON.txt","folder/"):
            self.assertIsNone(document_name(name))
    def test_local_selection_collision(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);archive=root/"data.zip";out=root/"out";out.mkdir()
            (out/"report.txt").write_text("keep")
            with zipfile.ZipFile(archive,"w") as z:
                z.writestr("docs/report.txt","new data")
                z.writestr("docs/skip.csv","not selected")
                z.writestr("../escape.txt","bad")
            progress=[]
            ok,failed=extract_documents(archive,["docs/report.txt","../escape.txt"],out,lambda n,t:progress.append((n,t)),threading.Event())
            self.assertEqual(len(ok),1);self.assertEqual(len(failed),1)
            self.assertEqual((out/"report.txt").read_text(),"keep")
            self.assertEqual((out/"report (1).txt").read_text(),"new data")
            self.assertFalse((out/"skip.csv").exists())
            self.assertFalse((root/"escape.txt").exists())
            self.assertEqual(progress,[(1,2),(2,2)])
    def test_cancelled(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);archive=root/"data.zip"
            with zipfile.ZipFile(archive,"w") as z:z.writestr("a.txt","data")
            cancel=threading.Event();cancel.set()
            self.assertEqual(extract_documents(archive,["a.txt"],root,lambda *a:None,cancel),([],[]))
            self.assertFalse((root/"a.txt").exists())

    def test_preserved_directory_and_folder_selection(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);archive=root/"docs.zip";out=root/"out";out.mkdir()
            with zipfile.ZipFile(archive,"w") as z:
                z.writestr("docs/a.txt","one")
                z.writestr("docs/sub/b.csv","two")
                z.writestr("other/c.txt","skip")
                z.writestr("docs/../bad.txt","unsafe")
            rows=[("docs/a.txt",3,3,False),("docs/sub/b.csv",3,3,False),("other/c.txt",4,4,False),("docs/../bad.txt",6,6,False)]
            names=selected_documents(rows,["docs/"])
            self.assertEqual(names,["docs/a.txt","docs/sub/b.csv"])
            ok,failed=extract_documents(archive,names,out,lambda *a:None,threading.Event(),preserve=True)
            self.assertEqual(len(ok),2);self.assertEqual(failed,[])
            self.assertEqual((out/"docs/a.txt").read_text(),"one")
            self.assertEqual((out/"docs/sub/b.csv").read_text(),"two")
            self.assertFalse((out/"other").exists())
