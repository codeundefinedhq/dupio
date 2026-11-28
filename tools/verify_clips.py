"""Scans the clip test sets (tools/make_clipset.sh) twice and checks every clip is
found where it was cut. Default: fingerprints from the last run, clip matching
from scratch, the sets side by side. --full: from scratch, one set at a time.
Usage: python3 tools/verify_clips.py [--full]"""
import json
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
SCRATCH = os.path.join(ROOT, "scratch")
# set -> {clip: (container, start s, mirrored[, sharper])}; a clip missing here must not be
# found. Sharper (default False): the clip is the better copy, listed to keep beside its container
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
    # the whole video re-cut to another shape: as long as the original
    "clipset-reframe": {
        "r1_reel_9x16.mp4": ("long.mp4", 0, False),
        "r2_square.mp4": ("long.mp4", 0, False),
    },
    # silent clips too short to be read in full for sparse keyframes alone
    "clipset-fewkeys": {
        "k1_8s_one_key.mp4": ("long.mp4", 40, False),
        "k2_15s_two_keys.mp4": ("long.mp4", 75, False),
        "k3_7s_one_key_mirrored.mp4": ("long.mp4", 101, True, True),
    },
    # piece is also inside wider.mp4, which is longer but blurrier: it goes to source.mp4
    "clipset-twohomes": {"piece.mp4": ("source.mp4", 8, False), "source.mp4": ("wider.mp4", 0, False, True)},
}


def scan(folder, cache):
    env = dict(os.environ, DEDUPE_CACHE=os.path.join(cache, "videos.marshal"))
    t = time.time()
    r = subprocess.run([sys.executable, os.path.join(ROOT, "src", "scanner", "dedupe.py"), folder, "--clips", "--cropped-clips"],
                       capture_output=True, text=True, env=env, cwd=ROOT)
    took = time.time() - t
    if r.returncode != 0:
        sys.exit(f"scan of {folder} failed:\n{r.stderr[-2000:]}")
    # a scan that finds nothing prints no report: every clip is then missing
    return json.loads(r.stdout) if r.stdout.strip() else {"groups": []}, took


def clips(report):
    """{clip: (container, start, mirrored, sharper)}; a sharper clip is listed to keep, not to trash."""
    return {os.path.basename(f["path"]): (os.path.basename(g["keep"]), f["clip_at"][0], f["mirrored"], bool(f.get("sharper")))
            for g in report["groups"] for f in g["remove"] if f.get("clip_at")}


FULL = "--full" in sys.argv


def run_set(name):
    """(first report, second report, their times): the second reads every cache."""
    folder = os.path.join(SCRATCH, name)
    if not os.path.isdir(folder):
        sys.exit(f"{folder} is missing: run tools/make_clipset.sh first")
    cache = os.path.join(SCRATCH, "cache-verify-clips", name)
    if FULL:
        shutil.rmtree(cache, ignore_errors=True)
    elif os.path.isdir(cache):
        # fingerprints stay (ffmpeg, the slow part); every clip match is worked out again,
        # so a change to the matching code is tested even though no file changed
        for f in os.listdir(cache):
            if not f.startswith("videos."):
                os.remove(os.path.join(cache, f))
    first, t1 = scan(folder, cache)
    second, t2 = scan(folder, cache)
    return first, second, t1, t2


with ThreadPoolExecutor(max_workers=1 if FULL else len(EXPECT)) as ex:
    runs = dict(zip(EXPECT, ex.map(run_set, EXPECT)))
wrong = 0
for name, expect in EXPECT.items():
    cold, warm, t_cold, t_warm = runs[name]
    found = clips(cold)
    if clips(warm) != found:
        wrong += 1
        print(f"BAD  {name}: the second scan found something else than the first")
    for clip in sorted(set(expect) | set(found)):
        want, got = expect.get(clip), found.get(clip)
        ok = (got is not None and want is not None and got[0] == want[0] and abs(got[1] - want[1]) <= 1.0
              and got[2] == want[2] and got[3] == (want[3] if len(want) > 3 else False))
        wrong += not ok
        print(f"{'ok ' if ok else 'BAD'}  {name}/{clip:26} want {want}  got {got}")
    print(f"     {name}: {'cold' if FULL else 'matching'} {t_cold:.1f} s, warm {t_warm:.1f} s")
print(f"\n{wrong} unexpected" if wrong else "\nall as expected")
sys.exit(1 if wrong else 0)
