import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src", "scanner"))
import clips  # noqa: E402
import fpcache  # noqa: E402


def fake_finds(ai):
    return [(ai + 1, 2.0, 3.5, False)], [(ai + 1, 0.5, 4.0, True, 1.0, 9.0)]


class ClipVoteCache(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        p = mock.patch.object(fpcache, "CACHE", os.path.join(self.dir.name, "videos.marshal"))
        p.start()
        self.addCleanup(p.stop)
        self.use([[(float(t), (i * 100 + t, i, None)) for t in range(5)] for i in range(6)])

    def use(self, tl):
        clips._CLIPS = (tl, [[t for t, _ in x] for x in tl], [60.0] * len(tl), (None, None), 12, 5.0)
        clips._CLIP_FILES = ([f"/v/{i}.mp4" for i in range(len(tl))], [(0, 0, 0, 0)] * len(tl))
        clips._CLIP_SKIP = set()

    def run_vote(self, finds=fake_finds):
        calls = []

        def counted(ai):
            calls.append(ai)
            return finds(ai)
        with mock.patch.object(clips, "_clip_finds", counted), mock.patch.object(clips, "progress"):
            return clips.all_clip_homes([{"path": p} for p in clips._CLIP_FILES[0]], 1), calls

    def test_rescan_reads_the_cache(self):
        first, calls = self.run_vote()
        self.assertEqual(calls, list(range(6)))
        again, calls = self.run_vote()
        self.assertEqual(calls, [])
        self.assertEqual(again, first)

    def test_any_changed_keyframe_votes_again(self):
        self.run_vote()
        tl = clips._CLIPS[0]
        tl[3][2] = (tl[3][2][0], (999, 3, None))
        self.use(tl)
        _, calls = self.run_vote()
        self.assertEqual(calls, list(range(6)))

    def test_cancel_keeps_the_finished_votes(self):
        def stop_at_4(ai):
            if ai == 4:
                raise KeyboardInterrupt
            return fake_finds(ai)
        with self.assertRaises(KeyboardInterrupt):
            self.run_vote(stop_at_4)
        (out, over), calls = self.run_vote()
        self.assertEqual(calls, [4, 5])
        self.assertEqual(list(out), list(range(6)))     # video order, cached or not
        self.assertEqual(out[0], fake_finds(0)[0])

    def test_unreadable_cache_votes_again(self):
        self.run_vote()
        with open(os.path.join(self.dir.name, "clipvotes.marshal"), "wb") as f:
            f.write(b"not marshal")
        _, calls = self.run_vote()
        self.assertEqual(calls, list(range(6)))



if __name__ == "__main__":
    unittest.main()
