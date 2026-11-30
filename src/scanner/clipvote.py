"""Clip voting with numpy: each clip keyframe's bucket hits vote for a
(video, offset bin, mirrored) key, one vote per keyframe per key, and the keys
with enough votes come back most-voted first, ties in first-seen order.

The index is CSR: every keyframe hash band (4 x 65536 keys) owns a slice of
two flat arrays (video, time), sorted longest video first. Probes are always a
keyframe's picture and mirror-image hashes; `slots` picks what is indexed.
Flat arrays are also what forked workers can share without copying."""
import numpy as np

BANDS = 4
KEYS = 1 << 16


class ClipIndex:
    def __init__(self, tl, durs, cap, slots=(0,)):
        counts = [len(x) for x in tl]
        n = sum(counts)
        self.koff = np.concatenate(([0], np.cumsum(counts))).astype(np.int64)
        self.kt = np.fromiter((t for x in tl for t, _ in x), np.float64, n)
        self.kh = np.array([h[:2] for x in tl for _, h in x], dtype=np.uint64).reshape(n, 2)
        # a slot's hash is None where that zoom of the frame was blank: not indexed
        slot = np.array([[h[k] if h[k] is not None else -1 for k in slots] for x in tl for _, h in x],
                        dtype=np.int64).reshape(n, len(slots))
        self.dur = durs = np.asarray(durs, np.float64)
        vid = np.repeat(np.arange(len(tl), dtype=np.int32), counts)
        # by key, then longest video first, then the order the loop adds them in:
        # every keyframe in that video order, then a stable sort of each band's
        # 16-bit values, which numpy does by radix (3x faster than a 3-key lexsort)
        by_len = np.argsort(-durs, kind="stable")
        lo, hi = self.koff[by_len], self.koff[by_len + 1]
        seq = np.repeat(lo - np.concatenate(([0], np.cumsum(hi - lo)[:-1])), hi - lo) + np.arange(n)
        keep = [seq[slot[seq, k] >= 0] for k in range(len(slots))]
        each = np.concatenate(keep)
        vals = np.concatenate([slot[x, k] for k, x in enumerate(keep)]).astype(np.uint64)
        if len(slots) > 1:              # longest video first in a bucket, whatever the slot
            pos = np.empty(n, np.int64)
            pos[seq] = np.arange(n)
            o = np.argsort(pos[each], kind="stable")
            each, vals = each[o], vals[o]
        order, size = [], []
        for b in range(BANDS):          # every keyframe goes in under each band
            band = ((vals >> np.uint64(16 * b)) & np.uint64(0xFFFF)).astype(np.uint16)
            order.append(each[np.argsort(band, kind="stable")])
            size.append(np.bincount(band, minlength=KEYS))
        order, size = np.concatenate(order), np.concatenate(size)
        self.ev, self.et = vid[order], self.kt[order]
        self.start = np.concatenate(([0], np.cumsum(size)[:-1]))
        self.end = self.start + size
        common = size > cap * len(slots)    # too common a pattern to mean anything
        self.end[common] = self.start[common]
        self.shift = np.arange(BANDS, dtype=np.uint64) * np.uint64(16)
        self.band = np.arange(BANDS, dtype=np.int64) * KEYS

    def candidates(self, ai, tol, need, longer):
        """[((video, mirrored), [offsets])] with at least `need` votes, most
        votes first, ties in the order the loop first saw them. Only videos after
        ai (overlaps) or at least `longer` s long (clips): no caller wants others."""
        a, b = self.koff[ai], self.koff[ai + 1]
        t = self.kt[a:b]
        # probe keys in the loop's order: keyframe, then mirrored, then band
        pk = (((self.kh[a:b, :, None] >> self.shift) & np.uint64(0xFFFF)).astype(np.int64)
              + self.band).reshape(-1)
        s, ln = self.start[pk], self.end[pk] - self.start[pk]
        total = int(ln.sum())
        if total == 0:
            return []
        cum = np.cumsum(ln)
        idx = np.arange(total) + np.repeat(s - (cum - ln), ln)
        ev = self.ev[idx]
        use = (ev > ai) | (self.dur[ev] >= longer)
        # a key never has more votes than its video has hits: most videos get a
        # stray hit or two, and dropping them first leaves less to sort
        busy = np.flatnonzero(use & (np.bincount(ev[use], minlength=len(self.dur))[ev] >= need))
        if len(busy) == 0:
            return []
        idx = idx[busy]
        probe = np.searchsorted(cum, busy, "right")
        q, mir = probe // (2 * BANDS), (probe // BANDS) % 2
        off = self.et[idx] - t[q]
        vbin = np.round(off / tol).astype(np.int64)   # half to even, like round()
        vote = ((ev[busy].astype(np.int64) * 2 + mir) << 32) + (vbin + (1 << 31))
        # q never decreases along the hits, so a stable sort by vote alone orders
        # them by (key, keyframe, hit): the 3-key lexsort cost 2x as much
        o = np.argsort(vote, kind="stable")
        sv, sq = vote[o], q[o]
        # one vote per keyframe per (video, offset bin, mirrored): its first hit
        first = np.ones(len(o), bool)
        first[1:] = (sv[1:] != sv[:-1]) | (sq[1:] != sq[:-1])
        g, gv = o[first], sv[first]
        cut = np.flatnonzero(np.diff(gv)) + 1
        starts = np.concatenate(([0], cut))
        count = np.diff(np.concatenate((starts, [len(g)])))
        strong = np.flatnonzero(count >= need)
        if len(strong) == 0:
            return []
        seen = np.minimum.reduceat(g, starts)[strong]    # first sighting
        strong = strong[np.lexsort((seen, -count[strong]))]
        # one tolist() for all, sliced in Python: per-candidate numpy indexing was
        # most of the vote (1,600 candidates a video on the synthetic library)
        offs, at, n = off[g].tolist(), starts[strong].tolist(), count[strong].tolist()
        return [((key >> 33, (key >> 32) & 1), offs[s:s + c])
                for key, s, c in zip(gv[starts[strong]].tolist(), at, n)]
