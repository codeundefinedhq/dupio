import bisect
import os
import random
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src", "scanner"))
import clips  # noqa: E402
from runtime import popcount  # noqa: E402


def sorted_pairs(tl, ts, ai, bi, off, mir, voted, want, tol):
    """The way _clip_homes picked them before: every pair sorted in Python."""
    pairs = sorted((popcount(h[0] ^ tl[bi][k][1][mir]), round(ts[bi][k] - t, 2))
                   for t, h in tl[ai]
                   for k in range(bisect.bisect_left(ts[bi], t + off - tol),
                                  bisect.bisect_right(ts[bi], t + off + tol)))
    return [o for _, o in pairs if o not in voted][:want]


class PairOffsets(unittest.TestCase):
    def test_same_offsets_as_sorting_every_pair(self):
        """Sorting every keyframe pair in Python took 1 s a video on a 20,000-video library."""
        R = random.Random(3)
        base = [R.getrandbits(63) for _ in range(6)]  # few pictures: many ties in distance

        def video(n, step):
            return [(round(i * step + R.random(), 3),
                     tuple(R.choice(base) ^ (1 << R.randrange(63)) for _ in range(2)) + (None,))
                    for i in range(n)]
        tl = [video(30, 2.0), video(200, 1.5)]
        durs = [60.0, 300.0]
        clips._CLIPS = clips.clip_index([{"kf": x, "dur": d} for x, d in zip(tl, durs)], False) + (12, 5.0)
        tl2, ts, _, _, _, tol = clips._CLIPS
        for off in (0.0, 13.37, 120.5, 299.0):
            for mir in (0, 1):
                for voted in (set(), {round(tl2[1][5][0] - tl2[0][0][0], 2)}):
                    for want in (0, 1, 3, 4):
                        self.assertEqual(clips._pair_offsets(0, 1, off, mir, voted, want),
                                         sorted_pairs(tl2, ts, 0, 1, off, mir, voted, want, tol))


class ClipStepProgress(unittest.TestCase):
    def test_each_reports_every_item_in_order(self):
        """The clip step's ffmpeg passes reported nothing: a large scan looked stuck after "Similar videos"."""
        from unittest import mock
        seen = []
        with mock.patch.object(clips, "progress", lambda *a: seen.append(a)):
            out = list(clips._each("Checking clips at exact times", lambda x: x * 2, [3, 1, 2], 2, str))
        self.assertEqual(out, [6, 2, 4])
        self.assertEqual([a[1:3] for a in seen], [(0, 3), (1, 3), (2, 3), (3, 3)])
        self.assertEqual(sorted(a[3] for a in seen[1:]), ["1", "2", "3"])

    def test_each_counts_a_finished_item_while_a_slow_one_runs(self):
        """Counted in input order, one slow pair held the count still for 30 s."""
        import threading
        from unittest import mock
        slow, seen = threading.Event(), []

        def fn(x):
            if x == "slow":
                slow.wait(5)
            return x

        def progress(*a):
            if not a[1]:
                return              # the 0 shown as the pass starts
            seen.append(a[3])
            if a[3] == "fast":
                slow.set()          # only reached if "fast" is counted before "slow" ends
        with mock.patch.object(clips, "progress", progress):
            out = list(clips._each("p", fn, ["slow", "fast"], 2, str))
        self.assertEqual((out, seen), (["slow", "fast"], ["fast", "slow"]))


class ClipHomes(unittest.TestCase):
    def test_exact_time_candidates_are_capped(self):
        """Only keyframe-verified homes were counted: every 2-vote video went to the
        exact-time check, 13 million pairs on a large library."""
        from unittest import mock
        tl = [[(float(i), (i, i, None)) for i in range(10)]] + [[(0.0, (99, 99, None))]] * 40
        clips._CLIPS = (tl, [[t for t, _ in x] for x in tl], [10.0] + [100.0] * 40, None, 12, 5.0)
        votes = [(((bi, 0), [1.0, 1.1]), True) for bi in range(1, 31)] + \
                [(((bi, 1), [2.0, 2.1]), False) for bi in (31, 32)]
        with mock.patch.object(clips, "_pair_offsets", lambda *a: []):
            homes = clips._clip_homes(0, votes)
        self.assertTrue(all(d is None for _, _, d, _ in homes))
        self.assertEqual(sorted({b for b, _, _, _ in homes}), list(range(1, clips.HOMES_TRIED + 1)) + [31, 32])


class ExactKeys(unittest.TestCase):
    def test_keys_whose_decode_starts_after_a_keyframe_go_first(self):
        """A clip keyframe 0.02 s past one of the long video's started its decode a frame
        early, before that keyframe: the whole GOP before was decoded (2.4 s, not 0.4 s)."""
        from unittest import mock
        kb = [float(k) for k in range(0, 120, 6)]
        tl = [[(t, (0, 0, None)) for t in (12.02, 18.3, 24.01, 30.4, 36.0, 42.5, 48.03, 54.2)],
              [(t, (0, 0, None)) for t in kb]]
        clips._CLIPS = (tl, [[t for t, _ in x] for x in tl], [60.0, 120.0], None, 12, 5.0)
        clips._CLIP_FILES = (["a", "b"], [(0, 0, 0, 0)] * 2)
        seen = []
        with mock.patch.object(clips, "frames_near", lambda p, times, th=1: seen.extend(times) or [[None] * 3 for _ in times]), \
                mock.patch.object(clips, "_margins", lambda: range(1)):
            clips._exact_distance(0, 1, 0.0, 0)
        self.assertEqual(sorted(round(t, 2) for t in seen[:2]), [18.3, 54.2])


class SharpenOnce(unittest.TestCase):
    def test_a_clip_with_several_homes_is_decoded_once(self):
        """Each candidate home decoded the clip's 20 s again: 64 decodes for 19 clips."""
        from unittest import mock
        import numpy as np

        class NoCache:
            def __init__(self, *a): pass
            def get(self, *a): return clips.filecache.MISSING
            def put(self, *a): pass
            def save(self): pass
        calls = []

        def hashed(path, crop, span, threads):
            calls.append((path, span))
            return np.array([0.0, 1.0, 2.0]), np.zeros((3, 2), np.uint64)
        tl = [[(0.0, (0, 0, None))]] * 3
        clips._CLIPS = (tl, [[0.0]] * 3, [10.0, 100.0, 100.0], None, 12, 5.0)
        clips._CLIP_FILES = (["a.mp4", "b.mp4", "c.mp4"], [(0, 0, 0, 0)] * 3)
        with mock.patch.object(clips, "_hashed", hashed), mock.patch.object(clips.filecache, "FileCache", NoCache), \
                mock.patch.object(clips, "progress", lambda *a: None):
            clips.sharpen_clip_offsets([(0, 1, 20.0, False), (0, 2, 40.0, False), (0, 1, 20.0, True)], 4)
        self.assertEqual(sorted(calls), [("a.mp4", (0.0, 10.0)), ("b.mp4", (15.0, 20.0)), ("c.mp4", (35.0, 20.0))])


class ClipStepStarts(unittest.TestCase):
    def test_each_pass_shows_its_line_before_the_first_item_ends(self):
        """The previous pass's 100% stayed on screen until the first item ended: the
        sound pass showed "Placing clips to the frame 64 / 64" for 22 s."""
        import threading
        from unittest import mock
        seen, gate = [], threading.Event()
        with mock.patch.object(clips, "progress", lambda *a: seen.append(a[:3])):
            it = clips._each("p", lambda x: gate.wait(5) and x, [1, 2], 2, str)
            t = threading.Thread(target=lambda: list(it))
            t.start()
            for _ in range(100):
                if seen:
                    break
                threading.Event().wait(0.01)
            before = list(seen)
            gate.set()
            t.join()
        self.assertEqual(before, [("p", 0, 2)])


class JudgeByVideo(unittest.TestCase):
    """_judge() decodes by long video in two rounds; its answers must be _exact_distance()'s."""

    def setUp(self):
        import random
        from picturehash import inset, window_hashes
        self.frame = lambda b, t: random.Random(f"{b}:{t:.3f}").randbytes(clips.GRID ** 2)

        def keyhash(b, t):
            h = window_hashes([self.frame(b, t + clips.SLACK[1])], [inset((0, 0, 0, 0), 0, clips.GRID)])[0][0]
            assert h is not None        # random noise is never blank
            return tuple(h) + (None,)
        # clip 0 is b=2 from 30 s; clip 1 a copy of clip 0; video 2 the long one
        ktimes = [1.0, 3.5, 6.2, 8.8, 11.4, 14.0]
        clip = [(t, keyhash(2, t + 30.0)) for t in ktimes]
        tl = [clip, list(clip), [(float(k), (0, 0, None)) for k in range(0, 120, 5)]]
        clips._CLIPS = (tl, [[t for t, _ in x] for x in tl], [15.0, 15.0, 120.0], (None, None), 12, 5.0)
        clips._CLIP_FILES = (["a.mp4", "a2.mp4", "b.mp4"], [(0, 0, 0, 0)] * 3)
        self.calls = []

        def by_runs(path, runs, threads=1):
            self.calls.append(sorted(t for r in runs for t in r))
            return {t: [self.frame(2, t + d) for d in clips.SLACK] for r in runs for t in r}
        self.patches = [mock.patch.object(clips.exactframes, "frames_by_runs", by_runs),
                        mock.patch.object(clips.exactframes, "seek_runs", lambda p, ts: [[t] for t in sorted(ts)]),
                        mock.patch.object(clips, "frames_near", lambda p, ts, th=1: [[self.frame(2, t + d) for d in clips.SLACK] for t in ts]),
                        mock.patch.object(clips, "progress", lambda *a: None)]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    def test_same_answers_as_one_at_a_time(self):
        tasks = [(a, 2, off, mir) for a in (0, 1) for off in (30.0, 29.95, 12.0, 70.0) for mir in (0, 1)]
        got = {}
        clips._judge(tasks, ("p1", "p2"), 4, got.__setitem__)
        self.assertEqual(got, {t: clips._exact_distance(*t) for t in tasks})
        self.assertIsNotNone(got[(0, 2, 30.0, 0)])

    def test_copies_share_one_decode_and_only_the_survivors_go_on(self):
        """Copies of a clip asked one video at the same times: 63% of the seeks were repeats."""
        tasks = [(0, 2, 30.0, 0), (1, 2, 30.0, 0), (0, 2, 70.0, 0), (1, 2, 70.0, 0)]
        clips._judge(tasks, ("p1", "p2"), 1, lambda t, d: None)
        first, rest = clips._exact_keys(0, 2, 30.0), clips._exact_keys(0, 2, 70.0)
        assert first and rest
        stage1 = sorted({k + o for (keys, _, cut), o in ((first, 30.0), (rest, 70.0)) for k, _ in keys[:cut]})
        self.assertEqual(self.calls, [stage1, sorted(k + 30.0 for k, _ in first[0][first[2]:])])

if __name__ == "__main__":
    unittest.main()


class FrameHashCache(unittest.TestCase):
    """Each exact-time frame was decoded again on every scan that needed it: after a
    Cancel, after a clip changed, or for a new clip asking the same times."""

    def run_decode(self, root, want, gave):
        asked, got = [], {}

        def decode(path, runs, threads=1):
            asked.extend(t for r in runs for t in r)
            return {t: gave(t) for r in runs for t in r}

        def trios(b, frames, margins):
            return {m: [None if None in f else [[7, 8]] * 3 for f in frames] for m in margins}
        with mock.patch.object(clips.fpcache, "CACHE", os.path.join(root, "videos.marshal")), \
                mock.patch.object(clips.exactframes, "seek_runs", lambda p, ts: [[t] for t in ts]), \
                mock.patch.object(clips.exactframes, "frames_by_runs", decode), \
                mock.patch.object(clips, "_hash_trios", trios), \
                mock.patch.object(clips, "progress", lambda *a: None):
            clips._decode_each("test", want, 2, lambda b, h: got.update({b: h}))
        return asked, got

    def setUp(self):
        import tempfile
        self.dir = tempfile.TemporaryDirectory()
        root = self.dir.name
        paths = [os.path.join(root, n) for n in ("a.mp4", "b.mp4")]
        for p in paths:
            with open(p, "wb") as f:
                f.write(b"x")
        clips._CLIPS = clips.clip_index([{"kf": [], "dur": 9.0}, {"kf": [], "dur": 60.0}], False) + (12, 5.0)
        clips._CLIP_FILES = (paths, [(0, 0, 0, 0), (4, 4, 0, 0)])

    def tearDown(self):
        self.dir.cleanup()

    def test_a_cached_frame_is_not_decoded_again(self):
        whole = lambda t: [b"p"] * 3  # noqa: E731
        asked, got = self.run_decode(self.dir.name, {1: {3.0, 4.5}}, whole)
        self.assertEqual(sorted(asked), [3.0, 4.5])
        again, got2 = self.run_decode(self.dir.name, {1: {3.0, 4.5, 9.0}}, whole)
        self.assertEqual(again, [9.0])
        self.assertEqual(got2[1][0][3.0], got[1][0][3.0])

    def test_a_frame_ffmpeg_failed_to_give_is_decoded_again(self):
        """A failed decode cached as blank would never match again."""
        self.run_decode(self.dir.name, {1: {3.0}}, lambda t: [b"p", None, b"p"])
        again, _ = self.run_decode(self.dir.name, {1: {3.0}}, lambda t: [b"p"] * 3)
        self.assertEqual(again, [3.0])

    def test_new_black_bars_are_not_served_old_hashes(self):
        whole = lambda t: [b"p"] * 3  # noqa: E731
        self.run_decode(self.dir.name, {1: {3.0}}, whole)
        clips._CLIP_FILES = (clips._CLIP_FILES[0], [(0, 0, 0, 0), (0, 0, 6, 6)])
        again, _ = self.run_decode(self.dir.name, {1: {3.0}}, whole)
        self.assertEqual(again, [3.0])
