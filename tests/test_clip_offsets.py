import bisect
import os
import random
import sys
import unittest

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


if __name__ == "__main__":
    unittest.main()
