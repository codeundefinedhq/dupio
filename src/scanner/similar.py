"""Videos and images that show the same thing, grouped, with the best copy first."""

from typing import Any
import bisect
import math
import os
from collections import defaultdict

import scancache
import verify
from runtime import begin_step
from media import AUDIO_MIN_CORR, CODEC_COST, FRAMES, GRID, MATCH
from naming import copied, naturalness
# what matching reads: a change to any of them matches again
MATCH_CODE = ("similar.py", "vidmatch.py", "media.py")
IMAGE_CODE = ("similar.py", "imgmatch.py")
from runtime import imgmatch, popcount, progress, shared_pool, stop_pool, vidmatch

STATIC_DIST = 4        # near-still videos must match this closely
IMAGE_ASPECT = 0.05    # log-ratio two aspect ratios may differ: resizes, not crops
# Rough bytes needed for the same picture quality, relative to JPEG (as CODEC_COST).
# Lossless formats cost more so a PNG re-save of a JPEG doesn't outrank the
# original (and drop its EXIF) just for being bigger.
IMAGE_COST = {".heic": 0.5, ".heif": 0.5, ".avif": 0.45, ".webp": 0.75,
              ".png": 2.0, ".gif": 2.0, ".tif": 3.0, ".tiff": 3.0, ".bmp": 6.0}


def dur_tolerance(longer):
    """How far two lengths may differ and still be the same footage: enough for a
    re-mux or a trimmed second, not enough to pair a 5 s clip with a 6 s one."""
    return max(0.75, 0.03 * longer)


def audio_corr(a, b):
    """Correlation of two loudness envelopes; None if either says nothing."""
    x, y = a.get("audio"), b.get("audio")
    if not x or not y or len(x) != len(y):
        return None
    pairs = [(p, q) for p, q in zip(x, y) if p is not None and q is not None]
    if len(pairs) < len(x) // 2:
        return None
    x, y = [p for p, _ in pairs], [q for _, q in pairs]
    mx, my = sum(x) / len(x), sum(y) / len(y)
    sxy = sum((p - mx) * (q - my) for p, q in zip(x, y))
    sxx = sum((p - mx) ** 2 for p in x)
    syy = sum((q - my) ** 2 for q in y)
    return sxy / math.sqrt(sxx * syy) if sxx and syy else None


def video_distance(a, b, maxd):
    """(mean frame distance, mirrored?, sound correlation) if a and b are the same
    footage, else None."""
    if abs(a["dur"] - b["dur"]) > dur_tolerance(max(a["dur"], b["dur"])):
        return None
    still = a["static"] and b["static"]
    limit = min(maxd, STATIC_DIST) if still else maxd
    best = None
    for mirrored in (0, 1):
        near, misses = [], 0
        for x, y in zip(a["frames"], b["frames"]):
            if x is None and y is None:
                continue                # both blank here: no evidence either way
            if x is None or y is None:
                misses += 1             # blank in one, picture in the other
                continue
            near.append(popcount(x[0] ^ y[mirrored]))
        if len(near) < FRAMES // 3:
            continue                    # too little picture to judge -- never guess
        if sum(d <= limit for d in near) < MATCH * (len(near) + misses):
            continue
        mean = sum(near) / len(near)
        if best is None or mean < best[0]:
            best = (mean, bool(mirrored))
    if best is None:
        return None
    corr = audio_corr(a, b)
    if still:
        # a near-still picture (slides, a talking head, a screen recording)
        # proves little on its own, so the sound has to agree -- or, with no
        # usable sound, the lengths must match almost exactly
        if corr is not None and corr < AUDIO_MIN_CORR:
            return None
        if corr is None and abs(a["dur"] - b["dur"]) > 0.25:
            return None
    # moving footage that matches frame for frame is the same video even if the
    # soundtrack was replaced (a re-upload with new music): no veto there
    return best[0], best[1], corr


def picture_pixels(v):
    """Picture area without black bars: padding makes a video bigger, not better."""
    t, b, l, r = v.get("bars") or (0, 0, 0, 0)
    return v["w"] * (GRID - l - r) // GRID * v["h"] * (GRID - t - b) // GRID


def quality(v):
    """Sort key, best first: resolution, then length (an untrimmed copy beats a
    trimmed one), then bitrate adjusted for codec efficiency, then name.
    A heuristic -- the app shows the numbers so you can overrule it.
    """
    # round to ~5% so two encodes of one size don't split on a rounding pixel
    pixels = round(math.log(max(picture_pixels(v), 1), 1.05))
    if v.get("image"):
        ext = os.path.splitext(v["path"])[1].lower()
        rate = v["size"] / IMAGE_COST.get(ext, 1.0)
        return (-pixels, -round(math.log(max(rate, 1), 1.5)), v["mtime"],
                copied(v["path"]), -round(naturalness(v["path"]), 3), v["path"])
    rate = coded_rate(v)
    # bitrates within ~1.5x of each other are encoder noise, not a real quality
    # gap; there the oldest file wins, since a source predates its re-encodes
    return (-pixels, -round(v["dur"]), -round(math.log(max(rate, 1), 1.5)),
            v["mtime"], copied(v["path"]), -round(naturalness(v["path"]), 3), v["path"])


def coded_rate(v):
    """Bytes per second, adjusted for how efficient the codec is (CODEC_COST)."""
    return v["size"] / v["dur"] / CODEC_COST.get(v.get("codec"), 1.5)


def better_clip(clip, full):
    """Is the clip a better copy of its part than the full video? More than 1.1x
    the pixels, or the same picture size at over 1.5x the codec-adjusted bitrate
    (within 1.5x is encoder noise, as in quality())."""
    cp, fp = picture_pixels(clip), picture_pixels(full)
    if cp > 1.1 * fp:
        return True
    return cp * 1.1 >= fp and coded_rate(clip) > 1.5 * coded_rate(full)


_MATCH: Any = None       # (videos, lengths, maxd), inherited by forked matching workers


def _matches_for(rows, vids=None, durs=None, maxd=None):
    """[(i, [(j, match)])] for each video i in rows: every j of near-equal length
    that matches i, in index order. Pure, so it can run in any process."""
    import bisect
    if vids is None or durs is None:
        vids, durs, maxd = _MATCH
    lo, hi = [], []
    for i in rows:
        a = vids[i]["dur"]
        tol = dur_tolerance(a * 1.05)
        lo.append(bisect.bisect_left(durs, a - tol))
        hi.append(bisect.bisect_right(durs, a + tol))
    # numpy drops the pairs whose frames fail, every row's window at once;
    # the few left get the full check (sound, still pictures)
    out = []
    for i, js in zip(rows, _frame_index(vids).passing(rows, lo, hi, maxd)):
        a = vids[i]
        found = []
        for j in js.tolist():
            m = video_distance(a, vids[j], maxd)
            if m is not None:
                found.append((j, m))
        out.append((i, found))
    return out


_FRAMES: tuple[Any, Any] = (None, None)      # (the videos list, its numpy frame index) per process


def _frame_index(vids):
    global _FRAMES
    if _FRAMES[0] is not vids:
        _FRAMES = (vids, vidmatch.FrameIndex(vids, FRAMES, STATIC_DIST, MATCH))
    return _FRAMES[1]


def all_matches(vids, maxd, jobs):
    """{i: [(j, match)]} for every video, compared over `jobs` processes. Each
    video's comparisons don't depend on the others, so they can run anywhere;
    the clustering that uses them stays in order, in one process."""
    durs = [v["dur"] for v in vids]
    n = len(vids)
    run = scancache.Run("videomatches", scancache.key(MATCH_CODE, (maxd,), (sorted(v.items()) for v in vids)),
                        lambda i, v: isinstance(i, int) and 0 <= i < n and isinstance(v, list))
    todo = [i for i in range(n) if i not in run.done]
    phase = "Matching similar videos"
    try:
        if jobs <= 1 or len(todo) < 2000:       # small sets: starting workers costs more
            for k in range(0, len(todo), 64):
                rows = todo[k:k + 64]
                for i, found in _matches_for(rows, vids, durs, maxd):
                    run.add(i, found)
                progress(phase, n - len(todo) + k + len(rows), n, vids[rows[-1]]["path"])
        else:
            _all_matches_pooled(todo, run, vids, durs, maxd, jobs, phase)
    finally:
        run.close()
    return dict(sorted(run.done.items()))


def _all_matches_pooled(todo, run, vids, durs, maxd, jobs, phase):
    from concurrent.futures import as_completed
    global _MATCH
    # forked workers share the videos and the numpy frame index built here,
    # instead of each receiving a copy and rebuilding it
    _MATCH = (vids, durs, maxd)
    _frame_index(vids)
    chunks = [todo[c::256] for c in range(256)]   # interleaved: even load
    done = len(vids) - len(todo)
    pool = shared_pool(jobs, __name__, "_MATCH")
    try:
        for fut in as_completed([pool.submit(_matches_for, c) for c in chunks if c]):
            part = fut.result()
            for i, found in part:
                run.add(i, found)
            done += len(part)
            progress(phase, done, len(vids), vids[part[-1][0]]["path"])
    except BaseException:
        stop_pool(pool)
        raise
    finally:
        _MATCH = None
    pool.shutdown()


def damaged_among(items, idxs, check):
    """The indices of `idxs` whose file `check` finds damaged."""
    found = check([items[i] for i in idxs])
    return {i for i in idxs if items[i]["path"] in found}


def lead(items, partners, check=None, phase=None):
    """Leader clustering: the best remaining file claims every unclaimed file
    that matches IT directly. No chaining (A~B~C never pulls in an A that
    doesn't match C), and every removal is backed by a direct comparison with
    the file being kept. With `check`, each leader is checked for damage; a
    damaged one drops behind every sound copy and the claiming runs again, so
    only the files about to be kept are ever read. [(leader, [(j, match)])]."""
    rank = [quality(v) for v in items]
    bad, seen = set(), set()
    while True:
        claimed = [False] * len(items)
        groups = []
        order = sorted(range(len(items)), key=lambda i: (i in bad, rank[i]))
        for n, i in enumerate(order, 1):
            if phase and not seen:
                progress(phase, n, len(items), items[i]["path"])
            if claimed[i]:
                continue
            others = [(j, m) for j, m in partners(i) if not claimed[j]]
            if others:
                claimed[i] = True
                for j, _ in others:
                    claimed[j] = True
                others.sort(key=lambda jm: (jm[0] in bad, rank[jm[0]]))
                groups.append((i, others))
        new = [i for i, _ in groups if i not in seen]
        if check is None or not new:
            return groups
        seen.update(new)
        found = damaged_among(items, new, check)
        if not found:
            return groups
        # the next leaders come from these groups: check them all now, so even
        # a group with every copy damaged settles in one more round, not one per copy
        rest = [j for i, others in groups if i in found for j, _ in others if j not in seen]
        seen.update(rest)
        bad |= found | damaged_among(items, rest, check)


def with_damage(v, **kw) -> dict[str, Any]:
    return dict(v, damage=verify.known(v["path"]), checked=verify.checked(v["path"]), **kw)


def safe_keep(k):
    """May the others in this group be removed? Only beside a kept copy proven
    sound, or one the user picked by number; unsure means nothing is removed."""
    return bool(k.get("chosen") or (k.get("checked") and not k.get("damage")))


def group_similar(vids, maxd, jobs=1, check=None):
    """Similar videos, grouped by lead(). Only videos of near-equal length are
    compared."""
    vids = sorted(vids, key=lambda v: v["dur"])
    matches = all_matches(vids, maxd, jobs)
    begin_step("Checking kept copies for damage")
    groups = [[with_damage(vids[i], dist=0.0, mirrored=False, corr=None)] +
              [with_damage(vids[j], dist=m[0], mirrored=m[1], corr=m[2]) for j, m in others]
              for i, others in lead(vids, lambda i: matches[i], check)]
    groups.sort(key=lambda g: sum(v["size"] for v in g[1:]), reverse=True)
    return groups


def aspect(v):
    """Orientation-free aspect ratio: ffmpeg reports a JPEG's stored size even
    when it applies the EXIF rotation, so width and height may come swapped."""
    return max(v["w"], v["h"]) / min(v["w"], v["h"])


def image_match(a, b, maxd):
    """(distance, mirrored?, None) if a and b show the same picture, else None."""
    if not a.get("hash") or not b.get("hash"):
        return None
    if abs(math.log(aspect(a) / aspect(b))) > IMAGE_ASPECT:
        return None
    d = [popcount(a["hash"][0] ^ b["hash"][m]) for m in (0, 1)]
    m = 0 if d[0] <= d[1] else 1
    return (float(d[m]), bool(m), None) if d[m] <= maxd else None


def group_images(imgs, maxd, check=None):
    """Grouped by lead(), as videos are. Candidates come from a band index:
    two hashes within maxd bits differ by at most maxd//4 bits in one of the four
    16-bit bands (pigeonhole), so probing each band with every flip of up to that
    many bits misses no pair."""
    import itertools
    imgs = [v for v in imgs if v.get("hash")]
    cuts = (0, 16, 32, 48, 63)
    flips = maxd // 4
    probes = [[sum(1 << b for b in bits)
               for k in range(flips + 1)
               for bits in itertools.combinations(range(cuts[n + 1] - cuts[n]), k)]
              for n in range(4)]
    hashes = [v["hash"] for v in imgs]
    close = _close_images(hashes, cuts, probes, maxd)
    # the hash test is done (close); the aspect one, a float compare, stays in
    # Python so numpy's own log can't tip a borderline case
    asp = [aspect(v) for v in imgs]
    memo = {}
    begin_step("Checking kept images for damage")

    def partners(i):
        if i not in memo:       # a re-run after a damaged leader asks again
            memo[i] = [(j, (float(d), mir, None)) for j, d, mir in close(i)
                       if abs(math.log(asp[i] / asp[j])) <= IMAGE_ASPECT]
        return memo[i]
    groups = [[with_damage(imgs[i], dist=0.0, mirrored=False, corr=None)] +
              [with_damage(imgs[j], dist=m[0], mirrored=m[1], corr=None) for j, m in others]
              for i, others in lead(imgs, partners, check, "Matching similar images")]
    groups.sort(key=lambda g: sum(v["size"] for v in g[1:]), reverse=True)
    return groups


def _close_images(hashes, cuts, probes, maxd):
    """i -> [(j, distance, mirrored)]: images whose hashes are within maxd bits
    of i's, among the candidates the band index gives, all found at once (cached
    for this exact list of hashes)."""
    run = scancache.Run("imagematches", scancache.key(IMAGE_CODE, (maxd, cuts), hashes),
                        lambda row, v: row == "all" and isinstance(v, dict))
    found = run.done.get("all")
    if found is None:
        found = defaultdict(list)
        pairs = imgmatch.close_pairs(hashes, cuts, probes, maxd)
        for i, j, d, m in zip(*(x.tolist() for x in pairs)):
            found[i].append((j, d, m))
        found = dict(found)
        run.add("all", found)
        run.close()
    return lambda i: found.get(i, ())
