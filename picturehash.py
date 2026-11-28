"""Perceptual picture hashes with numpy: the low 8x8 DCT frequencies of a frame
against their median, robust to re-encoding, scaling, brightness and small
overlays. Each comes with the hash of the frame's mirror image."""
import math

import numpy as np

N = 32                 # the DCT input, after the crop
FLAT = 8               # a frame whose brightness spans less than this is blank
ZOOMS = (2, 4, 6, 8, 10)   # clip index: margins cut off each side, in 64ths of the frame
MARGINS = range(ZOOMS[-1] + 2)   # exact-time check: every margin, one past the last indexed
_COS = np.cos((2 * np.arange(N)[None, :] + 1) * np.arange(8)[:, None] * np.pi / (2 * N))
# mirroring a picture left-right flips the sign of odd horizontal frequencies
_MIRROR = np.where(np.arange(64) % 2 == 1, -1.0, 1.0)
# the DC term (first bit) says only "how bright", so it is left out
_WEIGHT = np.array([0] + [1 << (63 - i) for i in range(1, 64)], dtype=np.uint64)


def inset(crop, m, grid):
    """`crop` (top, bottom, left, right) with m/64 of the picture inside it cut
    off each side: the same zoom whatever black bars the frame has."""
    t, b, l, r = crop
    dy, dx = round((grid - t - b) * m / 64), round((grid - l - r) * m / 64)
    return (t + dy, b + dy, l + dx, r + dx)


def windows(grid, smallest, shape=1.0):
    """Every crop of a grid-px frame whose width is `shape` x its height, its
    longer side down to `smallest` px, at every whole-pixel position:
    (top, bottom, left, right). Shape 1 keeps the frame's own proportions."""
    out = []
    for s in range(grid, smallest - 1, -1):
        h, w = (s, round(s * shape)) if shape <= 1 else (round(s / shape), s)
        if min(w, h) >= 4:
            out += [(y, grid - h - y, x, grid - w - x)
                    for y in range(grid - h + 1) for x in range(grid - w + 1)]
    return out


def best_window(clip, trios, wins, maxd, match, shortlist=60):
    """(mean bits, window, mirrored) for the crop of the long video's frames that
    matches the clip's keyframe hashes, or None. `trios` holds the long video's
    frames around each keyframe's time. The first keyframe ranks every window;
    only the best `shortlist` are tried on all of them, one window for all."""
    n = len(trios[0])
    pick = []
    for w in wins:
        hs = [h for h in hashes(trios[0], w) if h]
        for mir in (0, 1):
            if hs:
                pick.append((min(bin(clip[0] ^ h[mir]).count("1") for h in hs), w, mir))
    pick.sort()
    flat = [px for trio in trios for px in trio]
    best = None
    for _, w, mir in pick[:shortlist]:
        hb = hashes(flat, w)
        ds = [min([bin(h ^ x[mir]).count("1") for x in hb[i * n:(i + 1) * n] if x], default=64)
              for i, h in enumerate(clip)]
        close = [x for x in ds if x <= maxd]
        if len(close) >= match * len(clip):
            m = sum(close) / len(close)
            if best is None or m < best[0]:
                best = (m, w, mir)
    return best


def _bits(coef):
    med = np.sort(coef[:, 1:], axis=1)[:, 31]
    return ((coef > med[:, None]) * _WEIGHT).sum(axis=1, dtype=np.uint64)


def hashes(frames, crop):
    """[[hash, mirror-image hash] or None] for square greyscale frames (bytes,
    or None), each read inside `crop` in pixels; None for a blank frame."""
    out: list[list[int] | None] = [None] * len(frames)
    have = [i for i, px in enumerate(frames) if px is not None]
    if not have:
        return out
    g = math.isqrt(len(frames[have[0]]))
    px = np.frombuffer(b"".join(frames[i] for i in have), np.uint8).reshape(-1, g, g)
    s = np.zeros((len(have), g + 1, g + 1), np.int64)
    s[:, 1:, 1:] = px.cumsum(1, dtype=np.int64).cumsum(2)
    t, b, l, r = crop
    k = np.arange(N)
    ya = t + k * (g - t - b) // N
    yb = np.maximum(ya + 1, t + (k + 1) * (g - t - b) // N)
    xa = l + k * (g - l - r) // N
    xb = np.maximum(xa + 1, l + (k + 1) * (g - l - r) // N)
    sums = (s[:, yb][:, :, xb] - s[:, ya][:, :, xb] - s[:, yb][:, :, xa] + s[:, ya][:, :, xa])
    img = sums / ((yb - ya)[:, None] * (xb - xa)[None, :])
    coef = (_COS @ img @ _COS.T).reshape(-1, 64)
    plain, mirror = _bits(coef).tolist(), _bits(coef * _MIRROR).tolist()
    blank = (img.max(axis=(1, 2)) - img.min(axis=(1, 2)) < FLAT).tolist()
    for j, i in enumerate(have):
        if not blank[j]:
            out[i] = [plain[j], mirror[j]]
    return out
