import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from archive_reader import filter_directory
from pzb_release import parse_build, parse_location, check_latest
from pzbflow import ArchivePage


class PzbBrowseTests(unittest.TestCase):
    def test_local_picker_uses_single_extensions_on_macos(self):
        for platform, compressed in (
            ("darwin", ("*.gz", "*.bz2", "*.xz")),
            ("win32", ("*.tar.gz", "*.tar.bz2", "*.tar.xz")),
        ):
            with self.subTest(platform=platform), patch("sys.platform", platform):
                dialog = Mock(return_value="sample.tar.gz")
                page = SimpleNamespace(app=SimpleNamespace(root=object(), native_dialog=dialog), start=Mock())
                ArchivePage.open_local(page)
                _, formats = dialog.call_args.kwargs["filetypes"][0]
                self.assertCountEqual(formats, ("*.zip", "*.ipsw", "*.tar", "*.tgz",
                                                "*.tbz", "*.tbz2", "*.txz", *compressed))
                page.start.assert_called_once_with("sample.tar.gz", False)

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

    def test_release_redirect(self):
        self.assertEqual(parse_location("/tihmstar/partialZipBrowser/releases/tag/48"),48)
        for location in ("https://example.invalid/tihmstar/partialZipBrowser/releases/tag/48","https://github.com/else/repo/releases/tag/48","https://github.com/tihmstar/partialZipBrowser/releases/tag/beta"):
            with self.assertRaises(ValueError):parse_location(location)
    @patch("pzb_release.api_build",return_value=48)
    @patch("pzb_release.redirect_build",side_effect=OSError("network"))
    def test_api_fallback(self,redirect,api):
        self.assertEqual(check_latest(),48)
        api.assert_called_once()
    @patch("pzb_release.api_build",side_effect=OSError("offline"))
    @patch("pzb_release.redirect_build",side_effect=ValueError("bad redirect"))
    @patch("pzb_release.time.sleep")
    def test_failure_detail(self,sleep,redirect,api):
        with self.assertRaisesRegex(RuntimeError,"bad redirect"):
            check_latest()
