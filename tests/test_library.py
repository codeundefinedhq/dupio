import argparse
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src", "scanner"))
import library  # noqa: E402


class CachedUnreadableVideo(unittest.TestCase):
    def test_rescan_with_cropped_clips(self):
        """A broken video in the cache crashed a rescan with clips on (TypeError: int + NoneType)."""
        path = os.path.abspath("broken.mp4")
        cache = {path: {"sig": [4, 1, 1], "fp": None}}
        args = argparse.Namespace(clips=True, cropped_clips=True, jobs=1)
        with mock.patch.object(library, "load_cache", return_value=cache), \
                mock.patch.object(library, "signature", return_value=[4, 1, 1]), \
                mock.patch.object(library, "prune_cache", return_value=[]), \
                mock.patch.object(library, "save_cache"):
            vids, imgs, by_bytes = library.fingerprint_all(".", args, [(4, path)])
        self.assertEqual((vids, imgs, by_bytes), ([], [], {path}))     # compared byte for byte

    def test_every_unreadable_file_is_named(self):
        paths = [os.path.abspath(f"broken{i:02}.mp4") for i in range(12)]
        cache = {p: {"sig": [4, 1, 1], "fp": None} for p in paths}
        args = argparse.Namespace(clips=False, cropped_clips=False, jobs=1)
        with mock.patch.object(library, "load_cache", return_value=cache), \
                mock.patch.object(library, "signature", return_value=[4, 1, 1]), \
                mock.patch.object(library, "prune_cache", return_value=[]), \
                mock.patch.object(library, "save_cache"), \
                mock.patch.object(library, "note") as note:
            library.fingerprint_all(".", args, [(4, p) for p in paths])
        logged = [c.args[0] for c in note.call_args_list]
        for p in paths:
            self.assertIn(f"  {os.path.relpath(p, '.')}", logged)
        self.assertFalse(any("more" in line for line in logged))


class CtimeInTheKey(unittest.TestCase):
    def scan(self, d, entry):
        import filecache
        path = os.path.join(d, "a.mp4")
        with open(path, "wb") as f:
            f.write(b"x" * 64)
        cache = {path: dict(entry(path), fp=None)}
        args = argparse.Namespace(clips=False, cropped_clips=False, jobs=1)
        with mock.patch.object(library, "load_cache", return_value=cache), \
                mock.patch.object(library, "prune_cache", return_value=[]), \
                mock.patch.object(library, "save_cache") as saved, \
                mock.patch.object(library, "note") as note:
            library.fingerprint_all(d, args, [(64, path)])
        logged = " ".join(c.args[0] for c in note.call_args_list)
        return cache[path], logged, saved, path, filecache.ctime(path)

    def test_an_entry_from_before_ctime_is_taken_once_and_given_it(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            entry, logged, saved, path, ct = self.scan(d, lambda p: {"sig": library.signature(p)})
        self.assertIn("Nothing to read", logged)
        self.assertEqual(entry["ctime"], ct)
        self.assertIn(path, saved.call_args.args[1])

    def test_an_edit_with_its_mtime_set_back_is_read_again(self):
        """The key was size, mtime and inode: such an edit reused a stale fingerprint."""
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            entry, logged, _, _, ct = self.scan(d, lambda p: {"sig": library.signature(p), "ctime": 1})
        self.assertIn("Reading 1 file", logged)


class WhyRead(unittest.TestCase):
    def test_each_reason_is_counted(self):
        def item(ap, need_fp):
            return (1, ap, ap, [1, 1, 1], need_fp, True, False)
        todo = [item("a", True), item("b", True), item("c", True), item("d", False), item("e", True)]
        cache = {"b": {}, "c": {}, "d": {}}
        self.assertEqual(library.why_read(todo, cache, {"c"}),
                         "2 new, 1 changed on disk, 1 cached by an older version, 1 only for clips")


if __name__ == "__main__":
    unittest.main()
