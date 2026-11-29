import json
import os
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src", "scanner"))
import leadin  # noqa: E402
import media  # noqa: E402


def probed(packets, start="0.000000"):
    out = json.dumps({"format": {"start_time": start}, "packets": packets}).encode()
    done = subprocess.CompletedProcess([], 0, stdout=out)
    return mock.patch.object(leadin.subprocess, "run", return_value=done)


class ProbeOffset(unittest.TestCase):
    def test_keyframe_without_pts_time(self):
        """AVI and raw H.264 packets carry no pts_time: this crashed the scan (KeyError)."""
        packets = [{"dts_time": "0.000000", "flags": "K__"}, {"pts_time": "2.0", "flags": "K__"}]
        with probed(packets):
            self.assertEqual(leadin.offset("old.avi"), 0.0)
        self.assertEqual(media.lead_in(packets, 0.0, 60.0), 0.0)     # a fresh read agrees

    def test_keyframe_after_lead_in(self):
        with probed([{"pts_time": "1.0", "flags": "___"}, {"pts_time": "2.5", "flags": "K__"}], "1.0"):
            self.assertEqual(leadin.offset("capture.ts"), 1.5)

    def test_no_keyframe(self):
        with probed([]):
            self.assertEqual(leadin.offset("empty.avi"), 0.0)


if __name__ == "__main__":
    unittest.main()
