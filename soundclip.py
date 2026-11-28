"""Finds where a clip sits in a longer video by its sound, for clips the picture
index can't place (a crop away from the centre). Each video keeps a loudness
timeline; keys say which way the loudness moves. See docs/scanner.md, "Clips placed by sound"."""
import subprocess

import numpy as np

RATE = 4000          # Hz decoded: plenty for loudness
HZ = 10              # timeline samples a second, stored as half-dB bytes
FLAT = 3             # half-dB spread under which a timeline is a steady hum: no use
STEP = 3             # samples averaged per key step (0.3 s)
BITS = 16            # rises and falls per key: 4.8 s of sound
UNSURE = 2           # a step this close (1 dB) may go either way: both are probed
MAX_UNSURE = 2       # keys with more unsure steps are too quiet or flat to probe
STRIDE = 2           # index every 2nd key position: half the memory, half the votes
VOTES = 4            # votes at one offset (to 0.2 s) needed to look closer
CAP = 64             # ignore keys this common (silence, steady music)
CORR = 0.9           # timeline correlation the clip must reach at its offset
FINE_HZ = 100        # the offset is refined on a 100 Hz loudness to a frame or so
TRIES = 3            # offsets per clip handed to the picture check


def _decode(path, start=None, dur=None):
    """Mono RATE Hz samples of the first audio stream, or None without one."""
    cmd = ["ffmpeg", "-v", "error", "-nostdin"]
    if start is not None:
        cmd += ["-ss", f"{max(0.0, start):.3f}", "-t", f"{dur:.3f}"]
    cmd += ["-i", path, "-vn", "-map", "0:a:0", "-ac", "1", "-ar", str(RATE), "-f", "s16le", "pipe:1"]
    try:
        r = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL, timeout=3600)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0 or len(r.stdout) < 2:
        return None
    return np.frombuffer(r.stdout[:len(r.stdout) // 2 * 2], "<i2").astype(np.float64)


def _loudness(a, hz):
    blk = RATE // hz
    n = len(a) // blk
    return 20 * np.log10(np.sqrt((a[:n * blk].reshape(n, blk) ** 2).mean(1)) + 1)


def timeline(path):
    """The loudness timeline (bytes, HZ a second, half-dB steps), or None when the
    video has no sound or only a steady one."""
    a = _decode(path)
    if a is None or len(a) < RATE:
        return None
    e = np.round(_loudness(a, HZ) * 2).clip(0, 255).astype(np.uint8)
    return e.tobytes() if e.std() >= FLAT else None


def _keys(e):
    """(key per position, unsure steps per position) of a timeline."""
    e = np.frombuffer(e, np.uint8).astype(np.float64)
    n = len(e) - STEP * (BITS + 1) + 1
    if n <= 0:
        return np.zeros(0, np.int64), np.zeros((0, BITS), bool)
    c = np.concatenate(([0.0], np.cumsum(e)))
    pos = np.arange(n)[:, None] + STEP * np.arange(BITS + 1)[None, :]
    d = np.diff((c[pos + STEP] - c[pos]) / STEP, axis=1)
    return ((d > 0) * (1 << np.arange(BITS))).sum(1), np.abs(d) < UNSURE


class SoundIndex:
    def __init__(self, timelines, durs):
        self.tl, self.dur = timelines, np.asarray(durs, np.float64)
        vid, pos, key = [], [], []
        for v, e in enumerate(timelines):
            if e is None:
                continue
            k, _ = _keys(e)
            k = k[::STRIDE]
            key.append(k)
            pos.append(np.arange(len(k), dtype=np.int32) * STRIDE)
            vid.append(np.full(len(k), v, np.int32))
        key = np.concatenate(key) if key else np.zeros(0, np.int64)
        o = np.argsort(key, kind="stable")
        self.vid = np.concatenate(vid)[o] if vid else np.zeros(0, np.int32)
        self.pos = np.concatenate(pos)[o] if pos else np.zeros(0, np.int32)
        size = np.bincount(key, minlength=1 << BITS)
        self.start = np.concatenate(([0], np.cumsum(size)[:-1]))
        self.end = np.where(size > CAP, self.start, self.start + size)

    def locate(self, ai, longer, slack):
        """[(video, offset s)] where clip ai's sound sits inside a video at least
        `longer` s long, running at most `slack` s past its end, best correlation
        first, at most TRIES."""
        if self.tl[ai] is None:
            return []
        k, unsure = _keys(self.tl[ai])
        probes, at = [], []
        for q in np.flatnonzero(unsure.sum(1) <= MAX_UNSURE):
            vs = {int(k[q])}
            for f in np.flatnonzero(unsure[q]):
                vs |= {v ^ (1 << int(f)) for v in vs}
            probes += vs
            at += [q] * len(vs)
        if not probes:
            return []
        probes, at = np.array(probes), np.array(at)
        s, ln = self.start[probes], self.end[probes] - self.start[probes]
        if ln.sum() == 0:
            return []
        hit = np.repeat(s - np.concatenate(([0], np.cumsum(ln)[:-1])), ln) + np.arange(ln.sum())
        q = np.repeat(at, ln)
        v, off = self.vid[hit], self.pos[hit] - q
        keep = (v != ai) & (self.dur[v] >= longer)
        v, off, q = v[keep], off[keep], q[keep]
        # one vote per clip position per (video, offset to 0.2 s)
        cell = np.unique(np.stack([v, off // 2, q]), axis=1)
        pair, votes = np.unique(cell[:2], axis=1, return_counts=True)
        out = []
        for i in np.flatnonzero(votes >= VOTES):
            b, o = int(pair[0, i]), int(pair[1, i]) * 2
            c, lag = self._corr(ai, b, o, round(slack * HZ))
            if c >= CORR:
                out.append((c, b, (o + lag) / HZ))
        out.sort(key=lambda x: -x[0])
        seen, best = set(), []
        for c, b, o in out:
            if (b, round(o)) not in seen:
                seen.add((b, round(o)))
                best.append((b, o))
        return best[:TRIES]

    def _corr(self, a, b, off, over):
        """(best correlation, lag) of a's timeline against b's from `off` samples,
        the clip inside b but for `over` samples at its end."""
        ea = np.frombuffer(self.tl[a], np.uint8).astype(np.float64)
        eb = np.frombuffer(self.tl[b], np.uint8).astype(np.float64)
        best = (-1.0, 0)
        for lag in range(-2, 3):
            o = off + lag
            if o < 0 or o + len(ea) > len(eb) + over:
                continue
            seg = eb[o:o + len(ea)]
            n = min(len(seg), len(ea))
            if n < HZ * 3 or ea[:n].std() == 0 or seg[:n].std() == 0:
                continue
            c = float(np.corrcoef(ea[:n], seg[:n])[0, 1])
            if c > best[0]:
                best = (c, lag)
        return best


def refine(clip, full, off, dur):
    """`off` (s) sharpened to about a frame on FINE_HZ loudness; `off` unchanged
    when the sound can't be read."""
    pad = 0.3
    a, b = _decode(clip, 0.0, dur), _decode(full, off - pad, dur + 2 * pad)
    if a is None or b is None:
        return off
    ea, eb = _loudness(a, FINE_HZ), _loudness(b, FINE_HZ)
    start = min(int(round(pad * FINE_HZ)), int(round(off * FINE_HZ)))
    best = (-2.0, 0)
    for lag in range(-start, int(2 * pad * FINE_HZ) - start + 1):
        seg = eb[start + lag:start + lag + len(ea)]
        n = min(len(seg), len(ea))
        if n < FINE_HZ or ea[:n].std() == 0 or seg[:n].std() == 0:
            continue
        c = float(np.corrcoef(ea[:n], seg[:n])[0, 1])
        if c > best[0]:
            best = (c, lag)
    return off + best[1] / FINE_HZ
