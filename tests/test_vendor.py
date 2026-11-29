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


if __name__ == "__main__":
    unittest.main()
