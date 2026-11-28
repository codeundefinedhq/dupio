#!/usr/bin/env python3
"""Short before/after benchmark of the scanner's slow steps, on real data from
the fingerprint cache. Every run should finish in about a minute.

    python3 tools/bench.py                    # working tree vs HEAD, every stage
    python3 tools/bench.py --old main~3 sim   # vs another commit, one stage
    python3 tools/bench.py --size 3000 clips  # a smaller slice

Each stage runs old and new code on the SAME slice, in a fresh process, and
prints the time and a hash of the result: the hashes must match unless the
change was meant to change results. Nothing in the real cache is written.
"""
import argparse
import os
import pickle
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCANNER = os.path.join(HERE, "src", "scanner")
STAGES = ("sim", "clips", "images", "cache")

# One stage in a child process: `dedupe` must be importable under that name so
# its worker processes can find their functions.
CHILD = r'''
import hashlib, json, os, pickle, shutil, sys, time
sys.path.insert(0, sys.argv[1])
import importlib
# the scanner's modules; a commit from before the split has everything in dedupe
MODS = [importlib.import_module(m) for m in ("dedupe", "similar", "clips", "fpcache", "media")
        if os.path.exists(os.path.join(sys.argv[1], m + ".py"))]
def get(name):
    return next(getattr(m, name) for m in MODS if hasattr(m, name))
def owner(name):          # where a setting lives, to point it at the copy
    return next(m for m in MODS if name in vars(m))
if __name__ == "__main__":
    stage, data, jobs = sys.argv[2], pickle.load(open(sys.argv[3], "rb")), int(sys.argv[4])
    def call(f, *a):        # older code may lack the jobs argument
        try:
            return f(*a, jobs)
        except TypeError:
            return f(*a)
    t = time.time()
    if stage == "sim":
        out = [[(v["path"], round(v["dist"], 4), v["mirrored"], v["corr"]) for v in g]
               for g in call(get("group_similar"), data, 12)]
    elif stage == "clips":
        found = call(get("find_clips"), data, 12, 5.0)
        out = [[(c["path"], [(x["path"], x["dist"], x.get("at"), x.get("shared")) for x in cl])
                for c, cl in z] for z in found]
    elif stage == "images":
        out = [[(v["path"], v["dist"], v["mirrored"]) for v in g]
               for g in get("group_images")(data, 6)]
    else:                   # cache: one save of a few changes into a copy
        fc = owner("CACHE")
        fc.CACHE = fc.OLD_CACHE = data     # the copy, never a real cache beside it
        c = get("load_cache")(); t = time.time()
        get("save_cache")(c, list(c)[:50])
        out = len(c)
    secs = time.time() - t
    print(json.dumps([round(secs, 2), hashlib.sha1(json.dumps(out).encode()).hexdigest()[:12]]))
'''


def slices(size, tmp):
    """{stage: pickled input}: a run of videos of neighbouring lengths (so real
    duplicate pairs stay together), images likewise by size, and a cache copy."""
    sys.path.insert(0, SCANNER)
    import fpcache
    import media
    t = time.time()
    cache = fpcache.load_cache()
    vids, imgs = [], []
    for p, e in cache.items():
        fp, sig = e.get("fp"), e.get("sig")
        if not fp or not sig:
            continue
        v = dict(fp, path=p, size=sig[0], mtime=sig[1])
        if fp.get("image"):
            imgs.append(v)
        elif "frames" in fp and os.path.splitext(p)[1].lower() in media.VIDEO_EXT:
            v["kf"] = media.timeline_for(e, media.kf_max_gap(5.0)) or None
            vids.append(v)
    vids.sort(key=lambda v: v["dur"])
    imgs.sort(key=lambda v: v["size"])
    mid_v = max(0, len(vids) // 2 - size // 2)
    mid_i = max(0, len(imgs) // 2 - size * 2)
    data = {"sim": vids[mid_v:mid_v + size],
            "clips": [v for v in vids[mid_v:mid_v + size] if v["kf"]],
            "images": imgs[mid_i:mid_i + size * 4]}   # images are cheaper per item
    paths = {}
    for k, v in data.items():
        paths[k] = os.path.join(tmp, k + ".pkl")
        pickle.dump(v, open(paths[k], "wb"))
    import shutil
    copy = os.path.join(tmp, os.path.basename(fpcache.CACHE))
    shutil.copy(fpcache.CACHE, copy)              # the real cache is never written
    paths["cache"] = os.path.join(tmp, "cache.pkl")
    pickle.dump(copy, open(paths["cache"], "wb"))
    print(f"slice: {len(data['sim'])} videos, {len(data['images'])} images, "
          f"full cache ({time.time() - t:.0f} s to prepare)\n")
    return paths


def run(code_dir, stage, data, jobs):
    r = subprocess.run([sys.executable, "-c", CHILD, code_dir, stage, data, str(jobs)],
                       capture_output=True, text=True, timeout=300, cwd=code_dir)
    if r.returncode:
        return None, r.stderr.strip().splitlines()[-1:]
    import json
    return json.loads(r.stdout.strip().splitlines()[-1]), None


def main():
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("stages", nargs="*", help="any of: " + " ".join(STAGES))
    ap.add_argument("--old", default="HEAD", help="git ref to compare against")
    ap.add_argument("--size", type=int, default=3000,
                    help="videos in the slice (default keeps a run near a minute)")
    ap.add_argument("--jobs", type=int, default=os.cpu_count() or 4)
    args = ap.parse_args()
    bad = set(args.stages) - set(STAGES)
    if bad:
        ap.error("unknown stage: " + " ".join(sorted(bad)))
    with tempfile.TemporaryDirectory() as tmp:
        old_dir = os.path.join(tmp, "old")
        os.mkdir(old_dir)
        # every module of the old commit: dedupe.py alone would import the new helpers.
        # They sit in src/scanner/, or in scanner/ or the top level in older commits.
        names = subprocess.run(["git", "-C", HERE, "ls-tree", "-r", "--name-only", args.old],
                               capture_output=True, text=True, check=True).stdout.splitlines()
        for name in (n for n in names if n.endswith(".py") and os.path.dirname(n) in ("", "scanner", "src/scanner")):
            src = subprocess.run(["git", "-C", HERE, "show", f"{args.old}:{name}"],
                                 capture_output=True, text=True, check=True).stdout
            open(os.path.join(old_dir, os.path.basename(name)), "w").write(src)
        paths = slices(args.size, tmp)
        print(f"{'stage':8} {args.old:>10} {'now':>8} {'speedup':>8}  same result")
        for st in args.stages or STAGES:
            (o, oerr), (n, nerr) = (run(old_dir, st, paths[st], args.jobs),
                                    run(SCANNER, st, paths[st], args.jobs))
            if oerr or nerr or o is None or n is None:
                print(f"{st:8} failed: {oerr or nerr}")
                continue
            same = "yes" if o[1] == n[1] else "NO  <-- results changed"
            print(f"{st:8} {o[0]:>9.1f}s {n[0]:>7.1f}s {o[0] / max(n[0], 0.01):>7.1f}x  {same}")


if __name__ == "__main__":
    main()
