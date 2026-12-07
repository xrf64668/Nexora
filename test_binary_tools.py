import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from binary_tools import BinaryFile, count_differences, find_bytes, find_difference, inspect_bytes, utf8_cells


class BinaryToolsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.cancel = threading.Event()

    def file(self, name, data):
        path = self.folder / name
        path.write_bytes(data)
        return BinaryFile.from_path(path)

    @patch("binary_tools.BLOCK_SIZE", 4)
    def test_search_matches_across_block_boundaries_in_both_directions(self):
        doc = self.file("data.bin", b"---XYZ---XYZ")
        self.assertEqual(find_bytes(doc, b"XYZ", 0, False, self.cancel), 3)
        self.assertEqual(find_bytes(doc, b"XYZ", 4, False, self.cancel), 9)
        self.assertEqual(find_bytes(doc, b"XYZ", 8, True, self.cancel), 3)
        self.assertIsNone(find_bytes(doc, b"XYZ", 10, False, self.cancel))

    @patch("binary_tools.BLOCK_SIZE", 4)
    def test_difference_navigation_in_both_files_and_empty_inputs(self):
        a = self.file("A.bin", b"0123456789")
        b = self.file("B.bin", b"0Z234567Y")
        empty = self.file("empty.bin", b"")
        self.assertEqual(count_differences(a, b, self.cancel), (2, 1, 0))
        self.assertEqual(count_differences(b, a, self.cancel), (2, 0, 1))
        self.assertEqual(count_differences(empty, empty, self.cancel), (0, 0, 0))
        self.assertEqual(find_difference(a, b, 0, False, self.cancel), 1)
        self.assertEqual(find_difference(a, b, 2, False, self.cancel), 8)
        self.assertEqual(find_difference(a, b, 9, False, self.cancel), 9)
        self.assertEqual(find_difference(a, b, 8, True, self.cancel), 8)
        self.assertEqual(find_difference(a, b, 7, True, self.cancel), 1)
        self.assertEqual(find_difference(empty, b, 20, True, self.cancel), 8)
        self.assertIsNone(find_difference(a, b, 10, False, self.cancel))
        self.cancel.set()
        self.assertIsNone(find_difference(a, b, 9, True, self.cancel))

    def test_data_inspection_and_changed_file(self):
        self.assertEqual(inspect_bytes(b"\x01\xff", "little")["i16"], "-255")
        self.assertEqual(inspect_bytes(b"\x01\xff", "big")["i16"], "511")
        self.assertEqual(inspect_bytes(b"\x3f\x80\x00\x00", "big")["f32"], "1")
        self.assertNotIn("u32", inspect_bytes(b"\xff", "little"))
        doc = self.file("mutable.bin", b"A")
        doc.path.write_bytes(b"AB")
        with self.assertRaisesRegex(OSError, "已被修改"):
            doc.read(0, 1)

    def test_utf8_cells_keep_original_byte_offsets(self):
        data = b"A\xff\n" + "字🙂".encode("utf-8") + b"Z\xe4"
        cells = utf8_cells(data)
        self.assertEqual(len(cells), len(data))
        self.assertEqual(cells, ["A", "·", "·", "字", "", "", "🙂", "", "", "", "Z", "·"])
