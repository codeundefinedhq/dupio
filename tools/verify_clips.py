"""Scans the clip test sets (tools/make_clipset.sh) twice, cold and warm, and
checks every clip is found where it was cut. Prints both times: compare them
with the old code to see a speed change. Usage: python3 tools/verify_clips.py"""
import json
import os
import shutil
import subprocess
import sys
import time

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
SCRATCH = os.path.join(ROOT, "scratch")
# set -> {clip: (container, start s, mirrored)}; a clip missing here must not be found
EXPECT = {
    "clipset": {
        "c1_plain.mp4": ("long.mp4", 30, False),
        "c2_small_sparse_keys.mp4": ("long.mp4", 47, False),
        "c3_mirrored.mp4": ("long.mp4", 70, True),
        "c4_letterbox.mp4": ("long.mp4", 85, False),
        "c5_short_9s.mp4": ("long.mp4", 10, False),
        "c6_colour.mp4": ("long.mp4", 52, False),
        "c7_crop.mp4": ("long.mp4", 95, False),
        "c8_dense_keys.mp4": ("long.mp4", 3, False),
        "c9_from_the_copy.mp4": ("long.mp4", 60, True),
    },
    "clipset-trim": {"clip_of_keeper.mp4": ("trimmed_sharp.mp4", 9, False)},
    # placed by sound; x1 (same sound, other picture) and x2 (new sound) must not be found
    "clipset-offcentre": {
        "o1_crop10_corner.mp4": ("long.mp4", 50, False),
        "o2_crop15_other_corner.mp4": ("long.mp4", 20, False),
        "o3_crop20_offcentre_small.mp4": ("long.mp4", 64, False),
        "o4_crop10_left_mirrored.mp4": ("long.mp4", 33, True),
        "o5_crop30_offcentre.mp4": ("long.mp4", 88, False),
        "o6_vertical_9x16.mp4": ("long.mp4", 6, False),
        "o7_square.mp4": ("long.mp4", 100, False),
    },
}


def scan(folder, cache):
    env = dict(os.environ, DEDUPE_CACHE=os.path.join(cache, "videos.marshal"))
    t = time.time()
    r = subprocess.run([sys.executable, os.path.join(ROOT, "dedupe.py"), folder, "-l", "--clips"],
                       capture_output=True, text=True, env=env, cwd=ROOT)
    took = time.time() - t
    if r.returncode != 0:
        sys.exit(f"scan of {folder} failed:\n{r.stderr[-2000:]}")
    return json.loads(r.stdout), took


def clips(report):
    return {os.path.basename(f["path"]): (os.path.basename(g["keep"]), f["clip_at"][0], f["mirrored"])
            for g in report["groups"] for f in g["remove"] if f.get("clip_at")}


wrong = 0
for name, expect in EXPECT.items():
    folder = os.path.join(SCRATCH, name)
    if not os.path.isdir(folder):
        sys.exit(f"{folder} is missing: run tools/make_clipset.sh first")
    cache = os.path.join(SCRATCH, "cache-verify-clips", name)
    shutil.rmtree(cache, ignore_errors=True)
    cold, t_cold = scan(folder, cache)
    warm, t_warm = scan(folder, cache)
    found = clips(cold)
    if clips(warm) != found:
        wrong += 1
        print(f"BAD  {name}: a warm scan found something else than the cold one")
    for clip in sorted(set(expect) | set(found)):
        want, got = expect.get(clip), found.get(clip)
        ok = got is not None and want is not None and got[0] == want[0] and abs(got[1] - want[1]) <= 1.0 and got[2] == want[2]
        wrong += not ok
        print(f"{'ok ' if ok else 'BAD'}  {name}/{clip:26} want {want}  got {got}")
    print(f"     {name}: cold {t_cold:.1f} s, warm {t_warm:.1f} s")
print(f"\n{wrong} unexpected" if wrong else "\nall as expected")
sys.exit(1 if wrong else 0)
