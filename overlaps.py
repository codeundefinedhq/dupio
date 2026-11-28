"""Partial overlaps: two videos that share a long stretch of footage while neither
holds the other (0-100 s and 50-150 s of one recording). Found with the clip
search's keyframe index. See docs/scanner.md, "Partial overlaps"."""
import bisect

MIN_SECONDS = 20.0    # shorter shared stretches are intros, logos, stock shots
MIN_SHARE = 0.5       # of the shorter video: a 30 s intro of two episodes is not this
MIN_KEYS = 5          # keyframes inside the shared stretch needed to judge it


def window(da, db, off):
    """The shared stretch in a's time, when a's t sits at b's t + off."""
    return max(0.0, -off), min(da, db - off)


def verify(state, a, b, off, mir, a0, a1, match, popcount):
    """Mean distance if a's keyframes inside [a0, a1] sit in b at `off`."""
    tl, ts, _, _, maxd, tol = state
    keys = [(t, h) for t, h in tl[a] if a0 <= t <= a1]
    if len(keys) < MIN_KEYS:
        return None
    ok = total = 0
    for t, h in keys:
        lo = bisect.bisect_left(ts[b], t + off - tol)
        hi = bisect.bisect_right(ts[b], t + off + tol)
        ds = [popcount(h[0] ^ tl[b][k][1][mir]) for k in range(lo, hi)]
        if ds and min(ds) <= maxd:
            ok += 1
            total += min(ds)
    return total / ok if ok >= match * len(keys) else None


def of(ai, state, match, popcount, still):
    """[(b, offset s, dist, mirrored, a0, a1)] for every later video b that shares
    a long stretch with video ai, neither holding the other. Each pair is found
    once, from its lower index."""
    tl, _, durs, index, _, tol = state
    x = tl[ai]
    if len(x) < MIN_KEYS or still([h for _, h in x]):
        return []
    tried, out = [], []
    for (bi, mir), offs in index.candidates(ai, 0.0, tol, MIN_KEYS):
        if bi <= ai:
            continue
        if len(tried) >= 8:
            break
        off = sorted(offs)[len(offs) // 2]      # median: the bin's real offset
        if any(b == bi and m == mir and abs(o - off) <= 2 * tol for b, o, m in tried):
            continue
        tried.append((bi, off, mir))
        da, db = durs[ai], durs[bi]
        a0, a1 = window(da, db, off)
        span = a1 - a0
        if span < MIN_SECONDS or span < MIN_SHARE * min(da, db):
            continue
        # one holds the other: a copy or a clip, which the other steps report
        if (a0 <= tol and a1 >= da - tol) or (a0 + off <= tol and a1 + off >= db - tol):
            continue
        d = verify(state, ai, bi, off, mir, a0, a1, match, popcount)
        if d is None:
            continue
        # footage that also fits half the stretch away is too uniform to place
        shifted = [off + s for s in (-span / 2, span / 2)]
        if any(verify(state, ai, bi, o, mir, *window(da, db, o), match, popcount) is not None
               for o in shifted if window(da, db, o)[1] - window(da, db, o)[0] >= MIN_SECONDS):
            continue
        out.append((bi, off, d, bool(mir), a0, a1))
    return out
