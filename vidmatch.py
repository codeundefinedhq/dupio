"""Video matching's frame test with numpy, for every candidate pair of a batch
of videos at once. It rejects exactly the pairs whose frames fail
similar.video_distance's test (in both orientations); the few that pass still go
through video_distance itself, so sound and still-picture rules are unchanged."""
import numpy as np

if not hasattr(np, "bitwise_count"):        # numpy < 2.0
    raise ImportError("numpy too old")

PEEK = 3        # frames tested first: 3 misses of 12 already fail a pair (MATCH 0.8)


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
        # which frames have a picture, one bit each
        self.bits = (self.has * (1 << np.arange(frames, dtype=np.uint64))).sum(1, dtype=np.uint64)
        self.dur = np.array([v["dur"] for v in vids], np.float64)
        self.static = np.array([bool(v["static"]) for v in vids])
        self.frames, self.static_dist, self.match = frames, static_dist, match

    def passing(self, rows, lo, hi, maxd):
        """[js] for each i in rows: the j in [lo, hi) of i, j != i, whose frames
        pass the test against i. All rows' pairs at once: one window per call
        spent more time in numpy's per-call cost than in the test."""
        rows, lo, hi = (np.asarray(x, np.int64) for x in (rows, lo, hi))
        ln = hi - lo
        cum = np.cumsum(ln)
        I = np.repeat(rows, ln)
        J = np.arange(int(cum[-1]) if len(cum) else 0) + np.repeat(lo - (cum - ln), ln)
        P = np.repeat(np.arange(len(rows)), ln)
        pair = J != I
        I, J, P = I[pair], J[pair], P[pair]
        da, dj = self.dur[I], self.dur[J]
        longer = np.maximum(da, dj)
        ok = np.abs(da - dj) <= np.maximum(0.75, 0.03 * longer)      # dur_tolerance
        limit = np.where(self.static[I] & self.static[J], min(maxd, self.static_dist), maxd)
        both = self.bits[I] & self.bits[J]
        near = np.bitwise_count(both).astype(np.int64)
        misses = np.bitwise_count(self.bits[I] ^ self.bits[J]).astype(np.int64)
        need = self.match * (near + misses)
        enough = near >= self.frames // 3
        # the first PEEK frames first: a pair failing there more than its slack
        # allows can't pass on all frames, and nearly every pair fails there
        live = np.zeros(len(I), bool)
        for hb in (self.h0, self.h1):           # as shot, and mirrored
            d = np.bitwise_count(self.h0[I, :PEEK] ^ hb[J, :PEEK])
            fail = ((d > limit[:, None]) & self.has[I, :PEEK] & self.has[J, :PEEK]).sum(1)
            live |= ~(near - fail < need)
        live &= ok & enough
        s = np.flatnonzero(live)
        Is, Js, ls = I[s], J[s], limit[s]
        bs = self.has[Is] & self.has[Js]
        frame_ok = np.zeros(len(I), bool)
        for hb in (self.h0, self.h1):
            d = np.bitwise_count(self.h0[Is] ^ hb[Js])
            good = ((d <= ls[:, None]) & bs).sum(1)
            frame_ok[s] |= ~(good < need[s])
        keep = (ok & frame_ok) | self.odd[J] | self.odd[I]
        return np.split(J[keep], np.cumsum(np.bincount(P[keep], minlength=len(rows)))[:-1])
