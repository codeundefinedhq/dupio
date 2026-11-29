import json
import os
import unittest

PINS = os.path.join(os.path.dirname(__file__), "..", "tools", "vendor.json")


class FfmpegPins(unittest.TestCase):
    def test_no_essentials_build(self):
        """gyan.dev's "essentials" ffmpeg has no libdav1d: the Windows package step failed."""
        with open(PINS, encoding="utf-8") as f:
            pins = json.load(f)
        urls = [p["url"] for target in pins.values() for p in target.get("ffmpeg", [])]
        self.assertTrue(urls)
        self.assertEqual([u for u in urls if "essentials" in u], [])


class GplText(unittest.TestCase):
    def test_kept_in_the_repo(self):
        """Downloading it from gnu.org timed out in CI and stopped a release."""
        with open(os.path.join(os.path.dirname(PINS), "GPL-3.0.txt"), encoding="utf-8") as f:
            self.assertIn("GNU GENERAL PUBLIC LICENSE", f.read())
        with open(PINS, encoding="utf-8") as f:
            self.assertNotIn("gnu.org", f.read())


if __name__ == "__main__":
    unittest.main()
