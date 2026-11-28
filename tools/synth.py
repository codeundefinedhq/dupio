#!/usr/bin/env python3
"""A synthetic fingerprint cache for tools/bench.py, for when no real library is
at hand: videos (12 frames and a keyframe timeline) with near-copies, mirrored
copies, clips and partial overlaps, and images with near-copies. Random but the
same on every run.

    python3 tools/synth.py [videos] [images]    # default 20000 40000

Writes scratch/synth/videos.json; bench it with
DEDUPE_CACHE="$PWD/scratch/synth/videos.marshal" python3 tools/bench.py --size 20000
(the .marshal path: the JSON beside it is converted once; the .json path is read as empty)"""
import json
import os
import random
import sys

R = random.Random(1)
NV = int(sys.argv[1]) if len(sys.argv) > 1 else 20000
NI = int(sys.argv[2]) if len(sys.argv) > 2 else 40000
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "scratch", "synth", "videos.json")


def H(n=2):
    return [R.getrandbits(63) for _ in range(n)]


def flip(h, k):
    h = list(h)
    for _ in range(k):
        for i in range(len(h)):
            h[i] ^= 1 << R.randrange(63)
    return h


def footage(dur):
    gap = R.choice((1.0, 2.0, 2.0, 4.0, 5.0, 10.0))
    t, out = 0.0, []
    h = H(7)            # a keyframe: picture, mirror image, five zooms
    while t < dur:
        # scenes: consecutive keyframes sometimes stay close
        h = flip(h, R.randrange(2, 6)) if R.random() < 0.4 else H(7)
        out.append([round(t, 2), h])
        t += gap * R.uniform(0.8, 1.2)
    return out


def audio():
    if R.random() < 0.3:
        return None
    return [R.uniform(2.5, 3.5) for _ in range(45)] + [None] * 3


def video(dur, kf, frames=None, static=False, au=None):
    if frames is None:
        frames = [H() for _ in range(12)]
    return {"dur": round(dur, 3), "w": R.choice((640, 960, 1280, 1920)), "h": 360,
            "codec": R.choice(("h264", "hevc", "mpeg4")), "frames": frames,
            "bars": [0, 0, 0, 0], "off": 0.0, "static": static, "audio": au}


def copy_of(v, kf):
    fr = [flip(x, R.randrange(0, 4)) if x else None for x in v["frames"]]
    mir = R.random() < 0.1
    if mir:
        fr = [[x[1], x[0]] if x else None for x in fr]
    au = [a + R.uniform(-0.02, 0.02) if a is not None else None for a in v["audio"]] \
        if v["audio"] else None
    d = v["dur"] * R.uniform(0.985, 1.015)
    nk = [[round(t + R.uniform(-0.6, 0.6), 2), flip(h, R.randrange(0, 3))]
          for t, h in kf]
    if mir:
        nk = [[t, [h[1], h[0]] + h[2:]] for t, h in nk]
    return dict(video(d, nk, fr, v["static"], au)), nk


def sub(kf, a, b, shift):
    return [[round(t - shift + R.uniform(-0.5, 0.5), 2), flip(h, R.randrange(0, 3))]
            for t, h in kf if a <= t <= b]


entries = {}
n = 0


def add(fp, kf):
    global n
    sig = [R.randrange(10 ** 5, 10 ** 9), 1700000000000000000 + n, n]
    entries[f"/syn/v/{n:06d}.mp4"] = {"sig": sig, "fp": fp, "kf": kf,
                                     "kf_full": False, "kf_gap": 10.0,
                                     "snd": None}
    n += 1


while n < NV:
    r = R.random()
    dur = min(7200.0, max(3.0, R.lognormvariate(4.5, 1.2)))
    if r < 0.06 and dur > 40:                         # a long video and clips of it
        kf = footage(dur)
        add(video(dur, kf, au=audio()), kf)
        for _ in range(R.randrange(1, 3)):
            ln = R.uniform(12.0, 0.6 * dur)
            s = R.uniform(0, dur - ln)
            add(video(ln, None, au=audio()), sub(kf, s, s + ln, s))
    elif r < 0.09:                                    # two overlapping parts
        d = R.uniform(80, 1500)
        kf = footage(d)
        c1, c2 = R.uniform(0.55, 0.75) * d, R.uniform(0.25, 0.45) * d
        add(video(c1, None, au=audio()), sub(kf, 0, c1, 0))
        add(video(d - c2, None, au=audio()), sub(kf, c2, d, c2))
    else:
        kf = footage(dur)
        st = R.random() < 0.05
        fr: list | None = None
        if st:
            b = H()
            fr = [flip(b, R.randrange(0, 2)) for _ in range(12)]
        if R.random() < 0.03:
            fr = (fr or [H() for _ in range(12)])
            for k in R.sample(range(12), 3):
                fr[k] = None
        v = video(dur, kf, fr, st, audio())
        add(v, kf)
        if R.random() < 0.1:                          # near-duplicates
            for _ in range(R.choice((1, 1, 1, 2, 3))):
                c, ck = copy_of(v, kf)
                add(c, ck)

ASPECTS = ((4000, 3000), (3000, 4000), (1920, 1080), (1080, 1920), (1000, 1000))
m = 0
while m < NI:
    w, h = R.choice(ASPECTS)
    hs = H()
    base = {"image": True, "w": w, "h": h, "hash": hs}
    group = [base]
    if R.random() < 0.1:
        for _ in range(R.choice((1, 1, 2, 4))):
            s = R.choice((1.0, 0.5, 0.25))
            hh = flip(hs, R.randrange(0, 4))
            if R.random() < 0.1:
                hh = [hh[1], hh[0]]
            group.append({"image": True, "w": int(w * s), "h": int(h * s), "hash": hh})
    if R.random() < 0.01:
        group[0] = dict(group[0], hash=None)
    for fp in group:
        entries[f"/syn/i/{m:06d}.jpg"] = {"sig": [R.randrange(10 ** 4, 10 ** 7),
                                                  1700000000000000000 + m, 10 ** 7 + m],
                                         "fp": fp}
        m += 1

os.makedirs(os.path.dirname(OUT), exist_ok=True)
with open(OUT, "w") as f:
    f.write(json.dumps({"version": 3, "frames": 12, "entries": entries},
                       separators=(",", ":")))
print(f"{OUT}: {n} videos, {m} images, "
      f"{sum(len(e.get('kf', [])) for e in entries.values())} keyframes")
