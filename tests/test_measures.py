import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pipeline"))
import measures  # noqa: E402


class Measured(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.path = self.folder / "moawee" / "measures.json"

    def test_the_last_times_count_and_are_kept(self):
        kept = measures.Measures(self.path)
        for seconds in (60, 5, 6, 7, 5, 6):
            kept.loaded("a", seconds)
        self.assertEqual(kept.load_s("a"), 6)  # the first is forgotten
        kept.keep("a", write_tps=8.6)
        self.assertEqual(measures.Measures(self.path).of("a"), {"load_s": 6, "write_tps": 8.6})
        self.assertEqual((kept.of("b"), kept.load_s("b", 10**9)), ({}, None))

    def test_the_disk_gives_the_least_a_first_load_can_take(self):
        kept = measures.Measures(self.path)
        kept.storage = {"read_mb_s": 68}
        self.assertEqual(kept.load_s("never", 1050 * 10**6), 15.4)
        self.assertEqual(kept.of("never"), {})  # an estimate is not a measure

    def test_a_damaged_file_or_a_full_disk_stops_nothing(self):
        self.path.parent.mkdir()
        for wrong in ("{", "[]", '{"models": 3}'):
            self.path.write_text(wrong, encoding="utf-8")
            self.assertEqual(measures.Measures(self.path).models, {})
        self.path.unlink()
        self.path.mkdir()
        measures.Measures(self.path.parent / "x" / ".." / "measures.json").loaded("a", 1)

    @unittest.skipUnless(hasattr(os, "posix_fadvise"), "Linux")
    def test_the_disk_is_read_once(self):
        file = self.folder / "model"
        file.write_bytes(os.urandom(2**20) * 64)
        kept = measures.Measures(self.path)
        kept.read_storage([self.folder / "missing", file])
        self.assertGreater(kept.storage["read_mb_s"], 0)
        self.assertEqual(json.loads(self.path.read_text())["storage"], kept.storage)
        kept.storage["read_mb_s"] = 1
        kept.read_storage([file])
        self.assertEqual(kept.storage["read_mb_s"], 1)


if __name__ == "__main__":
    unittest.main()
