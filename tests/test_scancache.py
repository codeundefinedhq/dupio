import os
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src", "scanner"))
import clips  # noqa: E402
import filecache  # noqa: E402
import fpcache  # noqa: E402
import similar  # noqa: E402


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


class MatchCache(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        p = mock.patch.object(fpcache, "CACHE", os.path.join(self.dir.name, "videos.marshal"))
        p.start()
        self.addCleanup(p.stop)

    def test_video_matches_come_back_until_a_video_changes(self):
        vids = [{"path": f"/v/{i}.mp4", "dur": 10.0 + i, "size": 5} for i in range(5)]
        calls = []

        def matches_for(rows, vids, durs, maxd):
            calls.extend(rows)
            return [(i, [(i + 1, (1.5, False, None))]) for i in rows]
        with mock.patch.object(similar, "_matches_for", matches_for), mock.patch.object(similar, "progress"):
            first = similar.all_matches(vids, 12, 1)
            again = similar.all_matches(vids, 12, 1)
            self.assertEqual((again, calls), (first, list(range(5))))
            vids[2] = dict(vids[2], size=6)
            similar.all_matches(vids, 12, 1)
        self.assertEqual(calls, list(range(5)) * 2)

    def test_image_matches_come_back_until_a_hash_changes(self):
        import numpy as np
        calls = []

        def close_pairs(hashes, cuts, probes, maxd):
            calls.append(1)
            return [np.array([0, 1]), np.array([1, 0]), np.array([2, 2]), np.array([False, False])]
        hashes = [(1, 2), (3, 4)]
        with mock.patch.object(similar.imgmatch, "close_pairs", close_pairs):
            first = similar._close_images(hashes, (0, 16, 32, 48, 63), [], 6)
            again = similar._close_images(hashes, (0, 16, 32, 48, 63), [], 6)
            self.assertEqual(len(calls), 1)
            self.assertEqual([list(again(i)) for i in (0, 1)], [list(first(i)) for i in (0, 1)])
            similar._close_images([(1, 2), (3, 5)], (0, 16, 32, 48, 63), [], 6)
        self.assertEqual(len(calls), 2)


class ClipCheckCache(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)

    def test_checks_are_saved_while_the_step_runs(self):
        # a SIGKILL skips every finally: only what put() saved on the way survives
        clip = os.path.join(self.dir.name, "a.mp4")
        open(clip, "wb").close()
        st = filecache.state(clip)
        beside = os.path.join(self.dir.name, "videos.marshal")
        with mock.patch.object(filecache, "CACHE_EVERY", -1):
            filecache.FileCache(beside, "clipchecks").put(clip, "f", [1.5, 0], st)
        self.assertEqual(filecache.FileCache(beside, "clipchecks").get(clip, "f", st), [1.5, 0])

    def test_cancel_drops_the_queued_checks(self):
        ran = []

        def check(i):
            time.sleep(0.001)       # 10 s if the whole queue runs
            ran.append(i)
            return i

        def cancel_at_3(phase, n, *rest):
            if n == 3:
                raise KeyboardInterrupt
        with mock.patch.object(clips, "progress", cancel_at_3), self.assertRaises(KeyboardInterrupt):
            list(clips._each("x", check, list(range(10000)), 1, str))
        self.assertLess(len(ran), 10000)


if __name__ == "__main__":
    unittest.main()
