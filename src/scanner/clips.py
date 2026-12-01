"""Clips cut from a longer video, and videos that share part of their footage."""

import bisect
import math
import os
import threading
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import numpy as np

import exactframes
import filecache
import overlaps
import verify
import scancache
import fpcache
from exactframes import SLACK, frames_near
from media import CLIP_EXACT_MIN, CLIP_MIN, GRID, MATCH, bars, display_size, stillness, timed_frames
from runtime import begin_step, clipvote, picturehash, popcount, progress, shared_pool, soundclip, stop_pool
from similar import IMAGE_ASPECT, better_clip, damaged_among, with_damage

EXACT_TRIES = 4        # --clips: offsets tried at exact times per candidate (cached)
EXACT_KEYS = 6         # --clips: clip keyframes compared at exact times, spread over it
ZOOM_KEYS = 2          # --clips: zoomed-in votes (video, mirrored) sent to the exact-time check per clip
HOMES_TRIED = 8        # --clips: (video, mirrored) votes checked per clip, most-voted first
EXACT_GOOD = 2.0       # --clips: mean bits at which an offset is taken without trying the rest
SHARPEN_SPAN = 20.0   # --clips: seconds of a clip read frame by frame to place it
CLIP_EXTRA = 0.5       # --clips: seconds a long video must add; less shifts no sample
BUCKET_CAP = 300       # --clips: ignore hash buckets this full (logos, black)
# what the clip vote runs: a change to any of them votes again
VOTE_CODE = ("clips.py", "clipvote.py", "overlaps.py", "media.py", "picturehash.py")


_CLIPS: Any = None       # the clip search's shared state, inherited by forked workers
_CLIP_FILES: Any = None  # (paths, black bars) of the same videos, for the exact-time check
_CLIP_SKIP: Any = None   # copies the similar step removes: containers only, never searched as clips


def clip_index(vids, cropped):
    """(keyframes, their times, lengths, (index, zoomed-in index or None)) for the
    clip search; the zoomed-in index only when looking for cropped clips. The index
    is flat arrays, which forked workers share instead of copying: a library's
    index passes 800 MB as Python tuples."""
    tl = [[(t, h) for t, h in (v.get("kf") or []) if h is not None] for v in vids]
    durs = [v["dur"] for v in vids]
    return (tl, [[t for t, _ in x] for x in tl], durs,
            (clipvote.ClipIndex(tl, durs, BUCKET_CAP),
             clipvote.ClipIndex(tl, durs, BUCKET_CAP, slots=range(2, 2 + len(picturehash.ZOOMS)))
             if cropped else None))


def _margins():
    """Crop margins the exact-time check tries: only the whole frame unless
    cropped clips are looked for."""
    return picturehash.MARGINS if _CLIPS[3][1] is not None else range(1)


def _clip_verify(a, b, off, mir):
    """Mean distance if clip a's keyframes sit in video b at `off` seconds."""
    import bisect
    tl, ts, _, _, maxd, tol = _CLIPS
    ok = total = 0
    for t, h in tl[a]:
        lo = bisect.bisect_left(ts[b], t + off - tol)
        hi = bisect.bisect_right(ts[b], t + off + tol)
        ds = [popcount(h[0] ^ tl[b][k][1][mir]) for k in range(lo, hi)]
        if ds and min(ds) <= maxd:
            ok += 1
            total += min(ds)
    n = len(tl[a])
    return total / ok if n and ok >= MATCH * n else None


def _clip_finds(ai):
    """(homes, overlaps) of video ai, from one vote over the index. Reads only
    the shared state, so any process can run it for any video."""
    tl, _, durs, (index, zoomed), _, tol = _CLIPS
    if ai in _CLIP_SKIP:
        return [], []
    x = tl[ai]
    # two votes are enough to look: the exact-time check, not the vote, decides
    homes_need = 2 if durs[ai] >= CLIP_MIN and len(x) >= CLIP_EXACT_MIN else math.inf
    over_need = overlaps.MIN_KEYS if len(x) >= overlaps.MIN_KEYS else math.inf
    need = min(homes_need, over_need)
    if need == math.inf or stillness([h for _, h in x]) < 2:
        return [], []                   # too few keyframes, or one frozen picture
    # any longer copy: the similar step samples by position, so even a trim
    # inside its 3% length window shifts every sample and is missed there
    longer = durs[ai] + CLIP_EXTRA
    votes = index.candidates(ai, tol, need, longer)
    plain = [c for c in votes if len(c[1]) >= homes_need and durs[c[0][0]] >= longer]
    # a cropped clip matches the long video zoomed in, never as it is. Random 2-vote
    # hits are 3x as common there, and each costs a decode: the best few only
    seen = {k for k, _ in plain}
    cropped = [c for c in (zoomed.candidates(ai, tol, homes_need, longer)
                           if zoomed is not None and homes_need < math.inf else [])
               if durs[c[0][0]] >= longer and c[0] not in seen][:ZOOM_KEYS]
    homes = _clip_homes(ai, [(c, True) for c in plain] + [(c, False) for c in cropped])
    shared = overlaps.of(ai, _CLIPS, MATCH, popcount,
                         [c for c in votes if len(c[1]) >= over_need])
    return homes, shared


def _exact_keys(a, b, off):
    """(clip a's keyframes to check in b at `off`, cheapest decode first; how many
    must match; how many go in the first decode), or None when too few lie inside b."""
    tl, ts, durs = _CLIPS[:3]
    keys = [(t, h) for t, h in tl[a] if 0 <= t + off <= durs[b] - 0.05]
    # most of the clip must lie inside b, as the keyframe check asks: a clip hanging
    # off its end matched on the few keyframes left over (8 s of a 30 s clip)
    if len(keys) < max(CLIP_EXACT_MIN, MATCH * len(tl[a])):
        return None

    def decode_cost(t):
        # from where the decode starts, a frame early: a time just past a keyframe
        # starts before it and decodes the whole GOP before (2.4 s CPU, not 0.4 s, at 720p)
        start = max(0.0, t + off + SLACK[0])
        k = bisect.bisect_right(ts[b], start) - 1
        return start - (ts[b][k] if k >= 0 else 0.0)
    keys = sorted(keys, key=lambda k: decode_cost(k[0]))[:EXACT_KEYS]
    need = next(c for c in range(len(keys) + 1) if c >= MATCH * len(keys))
    # a crop is the same all through a clip: one margin. The cheapest keyframes that
    # alone can fail every margin go first, so a wrong candidate skips the costly rest
    return keys, need, len(keys) - need + 1


def _hash_trios(b, trios, margins):
    """{crop margin: per trio of video b's frames, their three hashes (None where blank)}."""
    bars, n = _CLIP_FILES[1], len(SLACK)
    flat = [px for trio in trios for px in trio]
    # every margin from one running-sum image: hashing per margin was most of
    # the step's time, and threads queued for Python's lock behind it
    hb = picturehash.window_hashes(flat, [picturehash.inset(bars[b], m, GRID) for m in margins])
    return {m: [h[i * n:(i + 1) * n] for i in range(len(trios))] for m, h in zip(margins, hb)}


def _score(mir, part, hashed, ds, misses):
    """Adds to ds ({crop margin: distances}) clip keyframes `part` against `hashed`
    ({margin: the matching frames' hashes, one trio per keyframe}); drops margins
    with more than `misses` misses."""
    maxd = _CLIPS[4]
    for m in list(ds):
        for (_, h), trio in zip(part, hashed[m]):
            hs = [popcount(h[0] ^ x[mir]) for x in trio if x]
            ds[m].append(min(hs) if hs else math.inf)
        if sum(x > maxd for x in ds[m]) > misses:
            del ds[m]


def _best(ds):
    """[mean distance, crop margin] of the margins left in ds."""
    maxd, best = _CLIPS[4], None
    for m, got in ds.items():
        close = [x for x in got if x <= maxd]     # at least `need`, so at least 3
        d = sum(close) / len(close)
        # the least crop that fits: noise must not call an uncut clip cropped
        if best is None or d < best[0] - 1:
            best = [d, m]
    return best


def _exact_distance(a, b, off, mir, threads=1):
    """[mean distance, crop margin] if clip a's keyframes match video b's frames
    decoded at exactly their times + off and cut in by one margin of _margins(), else
    None. _judge() gives the same answers for many at once; this decodes one alone."""
    plan = _exact_keys(a, b, off)
    if plan is None:
        return None
    keys, need, cut = plan
    ds = {m: [] for m in _margins()}
    for part in (keys[:cut], keys[cut:]):
        if part:
            near = frames_near(_CLIP_FILES[0][b], [t + off for t, _ in part], threads)
            _score(mir, part, _hash_trios(b, near, list(ds)), ds, len(keys) - need)
            if not ds:
                return None
    return _best(ds)


def _each(phase, fn, items, jobs, path_of):
    """fn over items on `jobs` threads, in order, with a progress line per item:
    these steps run ffmpeg for minutes on a large library, and without one the
    app showed the last step's line all that time, as if stuck."""
    from concurrent.futures import as_completed
    progress(phase, 0, len(items))     # else the last step's 100% shows until one ends
    ex = ThreadPoolExecutor(max_workers=max(1, jobs))
    try:
        futs = {ex.submit(fn, item): item for item in items}
        # counted as each finishes: in input order, one slow pair held the count
        # still for 30 s while the other threads went on
        for n, fut in enumerate(as_completed(futs), 1):
            progress(phase, n, len(items), path_of(futs[fut]))
        yield from (fut.result() for fut in futs)
    finally:
        # on Cancel, drop what has not started: waiting for it (a `with` block) ran the
        # whole queue until the app's SIGKILL, and the caller never saved its cache
        ex.shutdown(wait=False, cancel_futures=True)


def _frame_fields(b, t, margins):
    """framehashes.marshal fields of video b's frames at time t, one per margin: the
    crop itself, not the margin, so new black bars never reuse old hashes."""
    return [f"{t:.3f}|{','.join(map(str, picturehash.inset(_CLIP_FILES[1][b], m, GRID)))}" for m in margins]


def _decode_each(phase, want, jobs, finish):
    """Hashes every long video b's frames at the times in want[b] for every margin and
    calls finish(b, {margin: {time: trio's hashes}}) once b is done. Times cached in
    framehashes.marshal are not decoded; the rest go longest video first, in parts
    over `jobs` threads, each part cached as it ends (a Cancel keeps it)."""
    paths, durs = _CLIP_FILES[0], _CLIPS[2]
    margins = list(_margins())
    cache = filecache.FileCache(fpcache.CACHE, "framehashes")
    items, left, hashed, sts, ready = [], {}, {}, {}, []
    for b in sorted(want, key=lambda b: (-durs[b], b)):
        sts[b] = filecache.state(paths[b])
        hashed[b] = {m: {} for m in margins}
        todo = []
        for t in sorted(want[b]):
            hits = [cache.get(paths[b], f, sts[b]) for f in _frame_fields(b, t, margins)]
            if any(h is filecache.MISSING for h in hits):
                todo.append(t)
            else:
                for m, h in zip(margins, hits):
                    hashed[b][m][t] = h
        if not todo:
            ready.append(b)
            continue
        runs = exactframes.seek_runs(paths[b], todo)
        parts = [runs[i:i + exactframes.RUNS_PER_FFMPEG] for i in range(0, len(runs), exactframes.RUNS_PER_FFMPEG)]
        left[b] = len(parts)
        items += [(b, part) for part in parts]
    lock, running = threading.Lock(), [0]

    def keep(b, got):
        at = list(got)
        by_m = _hash_trios(b, [got[t] for t in at], margins)
        for k, t in enumerate(at):
            # a frame ffmpeg failed to give is decoded again next scan, never cached as blank
            if all(px is not None for px in got[t]):
                for m, f in zip(margins, _frame_fields(b, t, margins)):
                    cache.put(paths[b], f, by_m[m][k], sts[b])
        return {m: dict(zip(at, by_m[m])) for m in margins}

    def one(item):
        b, part = item
        with lock:
            running[0] += 1
            # the cores other parts leave idle: frame threads decode the same
            # bytes, and a 720p check runs 3.7x faster on 8 of them
            threads = max(1, jobs // running[0])
        try:
            got = keep(b, exactframes.frames_by_runs(paths[b], part, threads))
        finally:
            with lock:
                running[0] -= 1
        with lock:
            for m in margins:
                hashed[b][m].update(got[m])
            left[b] -= 1
            done = hashed.pop(b) if not left[b] else None
        if done is not None:
            finish(b, done)
    try:
        for b in ready:
            finish(b, hashed.pop(b))
        for _ in _each(phase, one, items, jobs, lambda item: paths[item[0]]):
            pass
    finally:
        cache.save()


def _judge(tasks, phases, jobs, record):
    """record(task, [distance, crop margin] or None) for each (a, b, off, mir) task,
    as _exact_distance() would give it, from two decoding rounds by long video: the
    first frames of every task (most fail there), then the rest for those still in."""
    live = {}
    for t in tasks:
        plan = _exact_keys(*t[:3])
        if plan is None:
            record(t, None)
        else:
            live[t] = (plan, {m: [] for m in _margins()})
    for stage, phase in enumerate(phases):
        want, of_b = defaultdict(set), defaultdict(list)
        for t, ((keys, _, cut), _) in live.items():
            of_b[t[1]].append(t)
            want[t[1]].update(k + t[2] for k, _ in (keys[:cut] if stage == 0 else keys[cut:]))

        def finish(b, hashed, stage=stage):
            for t in of_b[b]:
                (keys, need, cut), ds = live[t]
                part = keys[:cut] if stage == 0 else keys[cut:]
                _score(t[3], part, {m: [hashed[m][k + t[2]] for k, _ in part] for m in ds}, ds, len(keys) - need)
                if not ds:
                    record(t, None)
                elif stage == 1 or not keys[cut:]:
                    record(t, _best(ds))
        _decode_each(phase, want, jobs, finish)
        live = {t: v for t, v in live.items() if v[1] and v[0][0][v[0][2]:]}


def exact_clip_checks(pending, jobs):
    """{(a, b, off, mir): [distance, crop margin] or None} for clip candidates the keyframes
    could not settle, decoded at exact times by long video (_judge()) and cached per
    pair of file states. Offsets for one clip and video are tried best lined-up
    first and stop at a near-perfect match. A match that also fits a clip-length
    away is footage too uniform to place, and counts as no match."""
    if not pending:
        return {}
    tl, ts, durs, _, maxd, _ = _CLIPS
    paths = _CLIP_FILES[0]
    cache = filecache.FileCache(fpcache.CACHE, "clipchecks")
    verdicts: dict[tuple, Any] = {}

    def field(a, b, off, mir):
        # the margins tried are part of the answer: a whole-frame "no" is no crop's "no"
        return f"{os.path.abspath(paths[b])}|{filecache.state(paths[b])}|{off:.2f}|{mir}|{len(_margins())}"

    def record(t, d):
        verdicts[t] = d
        cache.put(paths[t[0]], field(*t), d, filecache.state(paths[t[0]]))

    def known(t) -> Any:
        if t not in verdicts:
            hit = cache.get(paths[t[0]], field(*t), filecache.state(paths[t[0]]))
            # a bare distance has no crop margin: worked out again
            if hit is None or isinstance(hit, list):
                verdicts[t] = hit
        return verdicts.get(t, filecache.MISSING)

    def cached(t) -> Any:
        d = known(t)
        if d is filecache.MISSING:          # only when the file's state can't be read
            d = _exact_distance(*t, threads=jobs)
            verdicts[t] = d
        return d

    def far(t):
        a, b, off, mir = t
        span = durs[a]
        return [(a, b, off + k * span, mir) for k in (-1, 1)
                if 0 <= off + k * span and off + (k + 1) * span <= durs[b]]

    def lined_up(t):
        # clip keyframes landing on a matching keyframe of b: the right offset
        # usually has the most, so the loop below reaches it first
        a, b, off, mir = t
        good = [d for c, h in tl[a]
                for k in range(bisect.bisect_left(ts[b], c + off - 0.05), bisect.bisect_right(ts[b], c + off + 0.05))
                if (d := popcount(h[0] ^ tl[b][k][1][mir])) <= maxd]
        return -len(good), min(good, default=math.inf)

    def placed(t):
        return not any(cached(f) is not None for f in far(t))

    def pair(tasks):
        # the closest match that passes the far test; the far test runs only
        # on a candidate that can still win
        seen = []
        for t in sorted(tasks, key=lined_up):
            d = cached(t)
            if d is not None and d[0] <= EXACT_GOOD and placed(t):
                return {t: d}       # a near-perfect match: the right offset
            if d is not None and d[0] > EXACT_GOOD:
                seen.append((d, t))
        for d, t in sorted(seen, key=lambda x: x[0][0]):
            if placed(t):
                return {t: d}
        return {}
    try:
        _judge([t for t in dict.fromkeys(pending) if known(t) is filecache.MISSING],
               ("Clip checks: first frames", "Clip checks: closer look"), jobs, record)
        # the far test of every match, decoded the same way: a superset of what pair()
        # asks, and matches are few (2% of the candidates on the repo's files)
        again = [f for t in pending if known(t) not in (None, filecache.MISSING) for f in far(t)]
        _judge([f for f in dict.fromkeys(again) if known(f) is filecache.MISSING],
               ("Clip checks: repeated footage", "Clip checks: repeated footage"), jobs, record)
        by_pair = defaultdict(list)
        for t in pending:
            by_pair[(t[0], t[1], t[3])].append(t)
        found = {}
        for tasks in by_pair.values():
            found.update(pair(tasks))
        return {t: found.get(t) for t in pending}
    finally:
        cache.save()


def _hashed(path, crop, span, threads):
    """(times, [hash, mirror-image hash] rows) of every frame in `span`, blank ones left out."""
    got = timed_frames(path, threads, False, span)
    hs = picturehash.hashes([px for _, px in got], crop) if got else []
    keep = [k for k, h in enumerate(hs) if h is not None]
    return (np.array([got[k][0] for k in keep]),
            np.array([hs[k] for k in keep], np.uint64).reshape(-1, 2))


def _sharpened(a, b, off, mir, threads=1, hashed=_hashed):
    """Clip a's offset in video b to the frame, from every frame of both around
    `off`; None when no offset matches. A clip read in full has pictures only every
    FULL_STEP s, so a cut between two of them can sit anywhere in that gap."""
    _, _, durs, _, maxd, tol = _CLIPS
    paths, crops = _CLIP_FILES
    span = min(durs[a], SHARPEN_SPAN)
    ta, ha = hashed(paths[a], crops[a], (0.0, span), threads)
    start = max(0.0, off - tol)
    tb, hb = hashed(paths[b], crops[b], (start, off + span + tol - start), threads)
    if len(ta) < CLIP_EXACT_MIN or not len(tb):
        return None
    best = None
    for o in np.unique(np.round(tb - ta[0], 3)):
        if abs(o - off) > tol:
            continue
        k = np.minimum(np.searchsorted(tb, ta + o - 0.02), len(tb) - 1)
        ds = np.where(np.abs(tb[k] - ta - o) <= 0.02, np.bitwise_count(ha[:, 0] ^ hb[k, int(mir)]), maxd + 1)
        # misses first: in a slow scene a wrong offset matches all but the frames
        # across a cut, and its mean can beat the right one's (tested)
        score = (int((ds > maxd).sum()), float(np.minimum(ds, maxd + 1).mean()))
        if score[0] <= (1 - MATCH) * len(ta) and (best is None or score < best[0]):
            best = (score, float(o))
    return best and best[1]


def sharpen_clip_offsets(loose, jobs):
    """{(a, b, off, mir): offset} for clips read in full, each placed frame by
    frame (cached per pair of file states); `off` stays where no frame lines up.
    Not for .ts and the like, whose seeks land late."""
    paths = _CLIP_FILES[0]
    cache = filecache.FileCache(fpcache.CACHE, "clipchecks")
    memo, locks, guard = {}, defaultdict(threading.Lock), threading.Lock()

    def hashed(path, crop, span, threads):
        # a clip with several candidate homes decoded its 20 s once per home
        # (64 decodes for 19 clips on the repo's test files)
        key = (path, tuple(crop), span)
        with guard:
            lock = locks[key]
        with lock:
            if key not in memo:
                memo[key] = _hashed(path, crop, span, threads)
            return memo[key]

    def one(t):
        a, b, off, mir = t
        if os.path.splitext(paths[b])[1].lower() in verify.STREAM:
            return off
        sa = filecache.state(paths[a])
        field = f"at|{os.path.abspath(paths[b])}|{filecache.state(paths[b])}|{off:.2f}|{mir}"
        hit = cache.get(paths[a], field, sa)
        if hit is filecache.MISSING:
            hit = _sharpened(a, b, off, mir, max(1, jobs // len(loose)), hashed)
            cache.put(paths[a], field, hit, sa)
        return off if hit is None else hit
    try:
        return dict(zip(loose, _each("Placing clips to the frame", one, loose, jobs, lambda t: paths[t[0]])))
    finally:
        cache.save()


def _content_aspect(i):
    """Width / height of video i's picture as it plays (rotation applied) inside
    its black bars, or None when ffprobe can't say."""
    size = display_size(_CLIP_FILES[0][i])
    if size is None:
        return None
    (w, h), (t, b, l, r) = size, _CLIP_FILES[1][i]
    return w * (GRID - l - r) / max(1, h * (GRID - t - b))


def _window_distance(a, b, off):
    """[mean distance, mirrored, cropped] if clip a's frames match one crop window
    of video b's frames at the same moments (+ off), else None. Both sides are
    decoded at evenly spaced times, so the clip's own keyframes don't matter."""
    _, _, durs, _, maxd, _ = _CLIPS
    paths, bars = _CLIP_FILES
    if off < -CLIP_EXTRA or off + durs[a] > durs[b] + CLIP_EXTRA:
        return None                     # the whole clip must lie inside b
    lo, hi = max(0.0, -off) + 0.1, min(durs[a], durs[b] - off) - 0.2
    if hi <= lo:
        return None
    times = [lo + (hi - lo) * (i + 0.5) / EXACT_KEYS for i in range(EXACT_KEYS)]
    mid = len(SLACK) // 2
    # both videos decode at once: b's frames at every moment, the few a shows blank dropped after
    with ThreadPoolExecutor(max_workers=2) as ex:
        theirs = ex.submit(frames_near, paths[b], [t + off for t in times])
        own = picturehash.hashes([trio[mid] for trio in frames_near(paths[a], times)], bars[a])
        keep = [i for i, h in enumerate(own) if h]
        if len(keep) < CLIP_EXACT_MIN:
            return None
        trios = [theirs.result()[i] for i in keep]
    # windows sit inside b's black bars, like every other hash of b
    t, bt, l, r = bars[b]
    sy, sx = (GRID - t - bt) / GRID, (GRID - l - r) / GRID
    # a clip of another shape (9:16 or 1:1 cut from 16:9) is a window of its shape
    sa, sb = _content_aspect(a), _content_aspect(b)
    if not sa or not sb:
        return None                     # shape unknown: no window can be trusted
    shape = sa / sb
    shape = 1.0 if abs(math.log(shape)) <= IMAGE_ASPECT else shape
    wins = list(dict.fromkeys(
        (t + round(y * sy), bt + round(y2 * sy), l + round(x * sx), r + round(x2 * sx))
        for y, y2, x, x2 in picturehash.windows(GRID, GRID - 2 * picturehash.MARGINS[-1], shape)))
    best = picturehash.best_window([h[0] for h in own if h], trios, wins, maxd, MATCH)
    if best is None:
        return None
    d, w, mir = best
    return [d, bool(mir), tuple(w) != tuple(bars[b])]


def sound_clip_homes(vids, homes, stand_in, jobs):
    """{clip: [(container, offset s, dist, mirrored, cropped)]} for clips the
    pictures placed nowhere: placed by their sound (soundclip.py), then confirmed
    on frames decoded there at any crop window. Cached per pair of file states."""
    durs = _CLIPS[2]
    paths = _CLIP_FILES[0]
    lone = [ai for ai in homes if not homes[ai] and ai not in _CLIP_SKIP and vids[ai].get("snd")
            and durs[ai] >= CLIP_MIN]
    if not lone:
        return {}
    progress("Indexing sound", 0, 0)  # 22 s on the repo's test files, with no other line
    index = soundclip.SoundIndex([v.get("snd") for v in vids], durs)
    # a partner as long as the clip counts too: a whole video re-cut to 9:16 or
    # square is a crop of all of it, which the similar step (whole frames) misses
    tasks = [(ai, bi, off) for ai in lone for bi, off in index.locate(ai, durs[ai] - CLIP_EXTRA, CLIP_EXTRA)]
    if not tasks:
        return {}
    cache = filecache.FileCache(fpcache.CACHE, "soundchecks")

    def check(task):
        ai, bi, off = task
        sa, sb = filecache.state(paths[ai]), filecache.state(paths[bi])
        field = f"{os.path.abspath(paths[bi])}|{sb}|{off:.1f}"
        hit = cache.get(paths[ai], field, sa)
        if hit is filecache.MISSING:
            fine = soundclip.refine(paths[ai], paths[bi], off, durs[ai])
            found = _window_distance(ai, bi, fine)
            hit = [fine] + found if found else None
            cache.put(paths[ai], field, hit, sa)
        return task, hit
    out = defaultdict(list)
    try:
        for (ai, bi, _), hit in _each("Placing clips by their sound", check, tasks, jobs, lambda t: paths[t[0]]):
            if hit is None:
                continue
            off, d, mir, cropped = hit
            if bi in stand_in:
                bi, mir = stand_in[bi][0], mir != stand_in[bi][1]
            if bi != ai:
                out[ai].append((bi, off, d, mir, int(cropped)))
    finally:
        cache.save()
    return dict(out)


def _pair_offsets(ai, bi, off, mir, voted, want):
    """The first `want` offsets that line a keyframe of clip ai up with one of video bi
    within `tol` of `off`, closest pictures first, then lowest offset; offsets in `voted`
    left out. Sorting every pair in Python was 94% of the clip vote (1 s a video)."""
    if want <= 0:
        return []
    index, tol = _CLIPS[3][0], _CLIPS[5]
    a0, b0 = index.koff[ai], index.koff[bi]
    t, tb = index.kt[a0:index.koff[ai + 1]], index.kt[b0:index.koff[bi + 1]]
    lo = np.searchsorted(tb, t + off - tol, "left")
    hi = np.searchsorted(tb, t + off + tol, "right")
    n = hi - lo
    total = int(n.sum())
    if total == 0:
        return []
    q = np.repeat(np.arange(len(t)), n)
    k = np.arange(total) - np.repeat(np.cumsum(n) - n, n) + np.repeat(lo, n)
    d = np.bitwise_count(index.kh[a0 + q, 0] ^ index.kh[b0 + k, mir])
    gap = tb[k] - t[q]
    out = []
    for dv in np.unique(d):         # ascending; Python's round() within a distance, as before
        for o in sorted(round(x, 2) for x in gap[d == dv].tolist()):
            if o not in voted:      # a repeated offset takes a try, as it always did
                out.append(o)
                if len(out) == want:
                    return out
    return out


def _clip_homes(ai, votes):
    """[(container, offset s, dist, mirrored)] for clip ai, from its strong votes,
    each with whether keyframes may settle it. A dist of None marks an offset left
    to exact_clip_checks()."""
    tl, ts, durs, _, _, tol = _CLIPS
    tried, sent, homes, asked = [], set(), [], set()
    for ((bi, mir), offs), plain in votes:
        # exact-time candidates count too: uncounted, every 2-vote video went to
        # ffmpeg (13 million pairs on a large library). Zoomed votes have their own cap
        if plain and len(tried) + len(asked) >= HOMES_TRIED:
            continue
        off = sorted(offs)[len(offs) // 2]      # median: the bin's real offset
        if any(b == bi and m == mir and abs(o - off) <= 2 * tol for b, o, m in tried):
            continue
        # keyframe-only evidence is loose (any keyframe within `tol`), so it needs
        # the full vote; a thinner vote goes straight to the exact-time check, and so
        # does a zoomed-in one: zooming footage passes the loose check uncropped
        d = _clip_verify(ai, bi, off, mir) if plain and len(offs) >= max(3, 0.2 * len(tl[ai])) else None
        if d is None:
            # the long video's keyframes fall elsewhere (a clip cut mid-scene,
            # denser keyframes): judged later on frames decoded at exact times.
            # Keyframes that line up give the offset to the frame, so each voted
            # offset is tried, most-voted first (a 5 s bin's median can be seconds off)
            exact = sorted({round(o, 2) for o in offs}, key=lambda o: (-sum(abs(x - o) < 0.05 for x in offs), abs(o - off)))
            # then offsets that line one clip keyframe up with a nearby keyframe of
            # the long video, closest pictures first (a vote can come from a wrong pair)
            exact += _pair_offsets(ai, bi, off, mir, set(exact), EXACT_TRIES - len(exact))
            asked.add((bi, mir))
            for o in exact[:EXACT_TRIES]:
                if (bi, o, mir) not in sent:
                    sent.add((bi, o, mir))
                    homes.append((bi, o, None, bool(mir)))
            continue
        tried.append((bi, off, mir))
        # A real clip sits at one place. If it also fits a clip-length or
        # more away, the footage is too uniform to place (a still slide, a
        # static camera), so it proves nothing -- leave it alone.
        span = durs[ai]
        far = [off + k * span for k in (-3, -2, -1, 1, 2, 3)
               if 0 <= off + k * span and off + (k + 1) * span <= durs[bi]]
        if any(_clip_verify(ai, bi, f, mir) is not None for f in far):
            continue
        homes.append((bi, off, d, bool(mir)))
    return homes


def _clip_chunk(rows):
    return [(ai,) + _clip_finds(ai) for ai in rows]


def all_clip_homes(vids, jobs):
    """({clip: homes}, {video: overlaps}) over `jobs` processes, which share the
    index built here (shared_pool). Each video's result is cached for this exact
    set of inputs (scancache), so a rescan or a scan after Cancel skips it."""
    n = len(vids)
    phase = "Finding clips inside longer videos"
    progress(phase, 0, n)
    tl, _, durs, (_, zoomed), maxd, tol = _CLIPS
    run = scancache.Run("clipvotes", scancache.key(
        VOTE_CODE, (_CLIP_FILES[0], sorted(_CLIP_SKIP), durs, maxd, tol, zoomed is not None), tl),
        lambda ai, v: isinstance(ai, int) and 0 <= ai < n and isinstance(v, (list, tuple)) and len(v) == 2)
    todo = [ai for ai in range(n) if ai not in run.done]
    try:
        if jobs <= 1 or len(todo) < 2000:
            for i, ai in enumerate(todo):
                progress(phase, n - len(todo) + i + 1, n, vids[ai]["path"])
                run.add(ai, _clip_finds(ai))
        else:
            from concurrent.futures import as_completed
            # interleaved: even load. At most 25 videos a chunk: the count moves only as
            # one ends, and 512 chunks of a big library held it at 0 for minutes
            k = max(512, len(todo) // 25)
            chunks = [todo[c::k] for c in range(k)]
            pool = shared_pool(jobs, __name__, "_CLIPS", "_CLIP_FILES", "_CLIP_SKIP")
            done = n - len(todo)
            try:
                for fut in as_completed([pool.submit(_clip_chunk, c) for c in chunks if c]):
                    part = fut.result()
                    for ai, homes, shared in part:
                        run.add(ai, (homes, shared))
                    done += len(part)
                    progress(phase, done, n, vids[part[-1][0]]["path"])
            except BaseException:
                stop_pool(pool)
                raise
            pool.shutdown()
    finally:
        run.close()
    # in video order, whichever came from the cache or finished first
    rows = sorted(run.done.items())
    return {ai: v[0] for ai, v in rows}, {ai: v[1] for ai, v in rows}


def find_clips(vids, maxd, tol, jobs=1, check=None, stays=None, cropped=False):
    """Videos that are a cut-out of a longer one, and pairs that only share part
    of their footage: ([(container, [clips])], [held], [overlapping pairs]).

    Every keyframe hash is indexed by four 16-bit bands; two pictures within a
    few bits share a band, so a clip's keyframes vote for (video, time offset)
    pairs, offsets rounded to `tol` seconds. Only the best-voted offsets are
    verified picture by picture: each clip keyframe against the longer video's
    keyframes within `tol` seconds of where it should be, in both orientations.
    The two files' keyframes never have to sit at the same moment."""
    global _CLIPS, _CLIP_FILES, _CLIP_SKIP
    at = {v["path"]: i for i, v in enumerate(vids)}
    # removed copy -> (its keeper, mirrored against it)
    stand_in = {at[p]: (at[k], mir) for p, (k, mir) in (stays or {}).items() if p in at and k in at}
    _CLIP_SKIP = set(stand_in)
    begin_step("Indexing keyframes")  # 11 s for 20,000 videos, with no other line
    _CLIPS = clip_index(vids, cropped) + (maxd, tol)
    _CLIP_FILES = ([v["path"] for v in vids], [v.get("bars") or (0, 0, 0, 0) for v in vids])
    try:
        begin_step("Voting for clips")
        homes, shared = all_clip_homes(vids, jobs)
        exact = {}

        def settled(ai):
            # a match inside a removed copy is a match inside the copy that stays,
            # but never the clip itself (a keeper trimmed shorter than its copy)
            out = []
            for bi, off, d, mir in homes[ai]:
                d, crop = exact.get((ai, bi, off, mir)) or (None, 0) if d is None else (d, 0)
                if bi in stand_in:
                    bi, mir = stand_in[bi][0], mir != stand_in[bi][1]
                if d is not None and bi != ai:
                    out.append((bi, off, d, mir, crop))
            return out

        def unsettled(inside):
            return [(ai, bi, off, mir) for ai in homes for bi, off, d, mir in homes[ai]
                    if d is None and inside(ai, bi)]
        begin_step("Checking clips at exact times")
        exact.update(exact_clip_checks(unsettled(lambda ai, bi: bi not in stand_in), jobs))
        # a removed copy is decoded only for clips its keeper does not already hold
        held = {ai: {h[0] for h in settled(ai)} for ai in homes}
        exact.update(exact_clip_checks(unsettled(
            lambda ai, bi: bi in stand_in and stand_in[bi][0] not in held[ai]), jobs))
        for ai in homes:
            homes[ai] = settled(ai)
        # whole-frame matches only: a crop is placed on its own frames already
        rough = [(ai, bi, off, mir) for ai in homes if vids[ai].get("kf_full")
                 for bi, off, _, mir, crop in homes[ai] if not crop]
        begin_step("Placing clips to the frame")
        at = sharpen_clip_offsets(rough, jobs)
        for ai in homes:
            homes[ai] = [(bi, at.get((ai, bi, off, mir), off), d, mir, crop) for bi, off, d, mir, crop in homes[ai]]
        if cropped:         # --cropped-clips: slow, so the user's choice (see "Slow passes are options" in docs/performance.md)
            begin_step("Placing clips by their sound")
            homes.update(sound_clip_homes(vids, homes, stand_in, jobs))
        # in clip order, as workers finish in any order: ties below depend on it
        contained = {ai: homes[ai] for ai in sorted(homes) if homes[ai]}
    finally:
        _CLIPS = _CLIP_FILES = _CLIP_SKIP = None     # free the index before grouping

    def place(bad):
        # longest clips first, so a clip of a clip ends up attached to a video
        # that is being kept; a clip is only removed when its container stays,
        # and never into a container found damaged
        removed, by_container, sharp_in = set(), defaultdict(list), defaultdict(list)
        for ai in sorted(contained, key=lambda i: -vids[i]["dur"]):
            homes = [c for c in contained[ai] if c[0] not in removed and c[0] not in bad]
            if not homes:
                continue
            # a video it is a plain copy of beats one it is sharper than: a longer, blurrier
            # look-alike would otherwise hold it as "both kept" and it would never be offered
            bi, off, d, mir, crop = max(homes, key=lambda c: (not better_clip(vids[ai], vids[c[0]]),
                                                              vids[c[0]]["dur"], -c[2]))
            start = max(0.0, off)
            clip = with_damage(vids[ai], dist=d, mirrored=mir, cropped=crop > 0,
                               at=(start, start + vids[ai]["dur"]))
            if better_clip(vids[ai], vids[bi]):
                # the clip is the better copy of that part, so both stay; listed
                # so the user can choose
                sharp_in[bi].append(dict(clip, sharper=True))
                continue
            removed.add(ai)
            by_container[bi].append(clip)
        keep = [bi for bi in list(by_container) + list(sharp_in) if bi not in removed]
        return removed, by_container, sharp_in, keep

    bad, seen = set(), set()
    while True:
        removed, by_container, sharp_in, keep = place(bad)
        new = [bi for bi in keep if bi not in seen]
        if check is None or not new:
            break
        seen.update(new)
        found = damaged_among(vids, new, check)
        if not found:
            break
        bad |= found
    out = [(with_damage(vids[bi], dist=0.0, mirrored=False), clips)
           for bi, clips in by_container.items() if bi not in removed]
    out.sort(key=lambda g: sum(v["size"] for v in g[1]), reverse=True)
    held = [(with_damage(vids[bi], dist=0.0, mirrored=False, hold=True), clips)
            for bi, clips in sharp_in.items() if bi not in removed]
    return out, held, overlap_groups(vids, shared, removed | set(stand_in))


def overlap_groups(vids, shared, removed):
    """One group per chain of videos sharing footage (overlaps.chains()): the
    longest first, every one with its place on the chain's timeline. All stay;
    nothing in it is ever suggested for the Trash. Clips already removed are left out."""
    pairs = [(ai, bi, off, d, mir) for ai in sorted(shared) for bi, off, d, mir, _, _ in shared[ai]
             if ai not in removed and bi not in removed]
    groups = []
    for (k, k0, k1, _, _), *rest in overlaps.chains(pairs, [v["dur"] for v in vids]):
        groups.append((with_damage(vids[k], dist=0.0, mirrored=False, hold=True, overlap=True, place=(k0, k1)),
                       [with_damage(vids[o], dist=d, mirrored=mir, place=(s, e)) for o, s, e, d, mir in rest]))
    return groups
