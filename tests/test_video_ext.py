import os
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src", "scanner"))
import media  # noqa: E402
import verify  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")


class VideoExtensions(unittest.TestCase):
    def test_the_app_and_the_scanner_list_the_same_videos(self):
        """.f4v, .asf, .mxf, .3g2 and .m2t (named in verify.STREAM) were never scanned."""
        src = open(os.path.join(ROOT, "src", "app", "app.ts"), encoding="utf-8").read()
        m = re.search(r"/\\\.\(([a-z0-9?|]+)\)\$/i\.test", src)
        assert m, "the app's video pattern moved"
        alts = m.group(1).replace("mpe?g", "mpg|mpeg")
        self.assertEqual({"." + x for x in alts.split("|")}, media.VIDEO_EXT)
        for ext in (".f4v", ".asf", ".mxf", ".3g2", ".m2t"):
            self.assertIn(ext, media.VIDEO_EXT)
        self.assertLessEqual(verify.STREAM | verify.LENGTH_PREFIXED, media.VIDEO_EXT)


if __name__ == "__main__":
    unittest.main()
