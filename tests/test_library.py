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
        notes = []
        with mock.patch.object(library, "load_cache", return_value=cache), \
                mock.patch.object(library, "signature", return_value=[4, 1, 1]), \
                mock.patch.object(library, "prune_cache", return_value=[]), \
                mock.patch.object(library, "save_cache"):
            vids, imgs, by_bytes = library.fingerprint_all(".", args, notes.append, [(4, path)])
        self.assertEqual((vids, imgs, by_bytes), ([], [], {path}))     # compared byte for byte


if __name__ == "__main__":
    unittest.main()
