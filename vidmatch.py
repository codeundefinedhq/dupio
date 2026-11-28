"""Video matching's frame test with numpy, for a whole window of candidates at
once. It rejects exactly the pairs whose frames fail dedupe.video_distance's
test (in both orientations); the few that pass still go through
video_distance itself, so sound and still-picture rules are unchanged."""
import numpy as np

if not hasattr(np, "bitwise_count"):        # numpy < 2.0
    raise ImportError("numpy too old")


class FrameIndex:
    def __init__(self, vids, frames, static_dist, match):
        n = len(vids)
        self.h0 = np.zeros((n, frames), np.uint64)
        self.h1 = np.zeros((n, frames), np.uint64)
        self.has = np.zeros((n, frames), bool)
        # a fingerprint with another frame count takes the exact path always
        self.odd = np.zeros(n, bool)
        for i, v in enumerate(vids):
            fr = v["frames"]
            if len(fr) != frames:
                self.odd[i] = True
                continue
            for k, x in enumerate(fr):
                if x is not None:
                    self.h0[i, k], self.h1[i, k] = x[0], x[1]
                    self.has[i, k] = True
        self.dur = np.array([v["dur"] for v in vids], np.float64)
        self.static = np.array([bool(v["static"]) for v in vids])
        self.frames, self.static_dist, self.match = frames, static_dist, match

    def passing(self, i, lo, hi, maxd):
        """Indices j in [lo, hi), j != i, whose frames pass the test against i."""
        js = np.arange(lo, hi)
        js = js[js != i]
        if len(js) == 0:
            return js
        da, dj = self.dur[i], self.dur[js]
        longer = np.maximum(da, dj)
        ok = np.abs(da - dj) <= np.maximum(0.75, 0.03 * longer)      # dur_tolerance
        limit = np.where(self.static[i] & self.static[js], min(maxd, self.static_dist), maxd)
        a_has, b_has = self.has[i], self.has[js]
        both = a_has & b_has
        either = a_has | b_has
        near = both.sum(1)
        misses = (either & ~both).sum(1)
        enough = near >= self.frames // 3
        frame_ok = np.zeros(len(js), bool)
        for hb in (self.h0, self.h1):           # as shot, and mirrored
            d = np.bitwise_count(self.h0[i] ^ hb[js])
            good = ((d <= limit[:, None]) & both).sum(1)
            frame_ok |= enough & ~(good < self.match * (near + misses))
        keep = (ok & frame_ok) | self.odd[js] | self.odd[i]
        return js[keep]
