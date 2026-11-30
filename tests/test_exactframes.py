import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src", "scanner"))
import exactframes  # noqa: E402


class SeekRuns(unittest.TestCase):
    def runs(self, path, times, keys):
        with mock.patch.object(exactframes.leadin, "mp4_keyframes", lambda p: keys):
            return exactframes.seek_runs(path, times)

    def test_times_between_the_same_keyframes_share_a_seek(self):
        self.assertEqual(self.runs("a.mp4", [12.0, 3.0, 4.5, 3.0, 11.0], [0.0, 10.0, 20.0]),
                         [[3.0, 4.5], [11.0, 12.0]])

    def test_a_keyframe_near_a_time_splits_the_run(self):
        """Header times are decode-order times, a frame off: a keyframe that close may sit on either side."""
        self.assertEqual(self.runs("a.mp4", [3.0, 9.98], [0.0, 10.0]), [[3.0], [9.98]])

    def test_stream_and_unknown_formats_seek_once_per_time(self):
        """A broken .ts recording gave other frames decoded on than seeked to (scratch/fmt/rec.ts)."""
        self.assertEqual(self.runs("a.ts", [3.0, 4.0], [0.0, 10.0]), [[3.0], [4.0]])
        self.assertEqual(self.runs("a.mkv", [3.0, 4.0], None), [[3.0], [4.0]])


class FramesByRuns(unittest.TestCase):
    def test_a_failed_run_is_decoded_one_time_at_a_time(self):
        """One bad seek must fail no other time: a retry of many at once failed them all again."""
        asked = []

        def near(path, times, threads=1):
            asked.append(list(times))
            return [[b"x"] * 3 for _ in times]
        with mock.patch.object(exactframes, "_decode_runs", lambda p, runs, th: [[None] * len(r) for r in runs]), \
                mock.patch.object(exactframes, "frames_near", near):
            got = exactframes.frames_by_runs("a.mp4", [[1.0, 2.0], [30.0]])
        self.assertEqual(asked, [[1.0], [2.0], [30.0]])
        self.assertEqual(got, {t: [b"x"] * 3 for t in (1.0, 2.0, 30.0)})


if __name__ == "__main__":
    unittest.main()
