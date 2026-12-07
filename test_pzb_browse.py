import unittest
from archive_reader import filter_directory
from pzb_release import parse_build

class PzbBrowseTests(unittest.TestCase):
    def test_directory(self):
        rows=[("docs/",0,0,True),("docs/readme.txt",8,4,False),("docs/sub/",0,0,True),("docs/sub/data.csv",10,6,False),("docs2/note.txt",5,3,False)]
        self.assertEqual([x[0] for x in filter_directory(rows,"docs",False)],["docs/readme.txt","docs/sub/"])
        self.assertEqual(len(filter_directory(rows,"docs/",True)),3)
        self.assertEqual([x[0] for x in filter_directory(rows,"",False)],["docs/"])
        self.assertEqual(filter_directory(rows,"missing",True),[])
    def test_release(self):
        self.assertEqual(parse_build({"tag_name":"48","draft":False,"prerelease":False}),48)
        for data in ({"tag_name":"invalid"},{"tag_name":"49","draft":True},{"tag_name":"49","prerelease":True},{}):
            with self.assertRaises(ValueError):parse_build(data)
