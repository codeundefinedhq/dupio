"""Partial overlaps: two videos that share a long stretch of footage while neither
holds the other (0-100 s and 50-150 s of one recording). Found with the clip
search's keyframe index. See docs/scanner.md, "Partial overlaps"."""
import bisect
from collections import defaultdict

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


def of(ai, state, match, popcount, votes):
    """[(b, offset s, dist, mirrored, a0, a1)] for every later video b that shares
    a long stretch with video ai, neither holding the other, from ai's votes of at
    least MIN_KEYS. Each pair is found once, from its lower index."""
    _, _, durs, _, _, tol = state
    tried, out = [], []
    for (bi, mir), offs in votes:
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


def chains(pairs, durs):
    """Videos linked by shared footage, through any number of others (0-60 s,
    40-100 s and 90-150 s of one recording are one chain), each placed on one
    timeline. pairs: [(a, b, off, dist, mirrored)], b's time = a's time + off.
    Returns per chain [(video, start, end, dist, mirrored)], the longest video
    first, then by start; dist and mirrored are against the video it was
    linked through, mirrored is against the first; the earliest start is 0."""
    links = defaultdict(list)
    for a, b, off, d, mir in pairs:
        links[a].append((b, -off, d, mir))      # b's time 0 sits at a's time -off
        links[b].append((a, off, d, mir))
    seen, out = set(), []
    for root in sorted(links, key=lambda v: (-durs[v], v)):
        if root in seen:
            continue
        # breadth first from the longest video: each one placed through the
        # first link that reaches it, so a 3-video chain needs no direct a-c pair
        place = {root: (0.0, 0.0, False)}
        todo = [root]
        seen.add(root)
        for v in todo:
            pos, _, flip = place[v]
            for w, shift, d, mir in links[v]:
                if w not in seen:
                    seen.add(w)
                    place[w] = (pos + shift, d, flip != mir)
                    todo.append(w)
        lo = min(p for p, _, _ in place.values())
        rows = [(v, p - lo, p - lo + durs[v], d, flip) for v, (p, d, flip) in place.items()]
        out.append([rows[0]] + sorted(rows[1:], key=lambda r: (r[1], r[0])))
    return out
