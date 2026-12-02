"""Runs the damage check on every video and image in samples/ and compares it
with what the folder says: Damaged/ must be flagged, everything else sound, except
a recording joined mid-stream, which is not proven sound (its first GOP is broken).
Usage: python3 tools/verify_samples.py   (after npm run samples)"""
import glob
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src", "scanner"))
import media  # noqa: E402
import verify  # noqa: E402

JOINED_MID_STREAM = {os.path.join("samples", "Camera", "match recording.ts")}
wrong = 0
for p in sorted(glob.glob("samples/**/*.*", recursive=True)):
    ext = os.path.splitext(p)[1].lower()
    if ext not in media.VIDEO_EXT | media.IMAGE_EXT:
        continue
    v = {"path": p, "image": True} if ext in media.IMAGE_EXT else {"path": p, "codec": (media.probe(p) or {}).get("codec")}
    reason = verify.damage(verify.command(v))[0]
    ok = bool(reason) == (os.sep + "Damaged" + os.sep in p or p in JOINED_MID_STREAM)
    wrong += not ok
    print(f"{'ok ' if ok else 'BAD'}  {(reason or 'sound')[:50]:50}  {p}")


def between_keyframes(src, dst):
    """A copy of src with one mid-file P-frame overwritten, its keyframes intact."""
    import json
    import random
    import shutil
    import subprocess
    pk = json.loads(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries",
                                    "packet=size,pos,flags", "-of", "json", src], capture_output=True).stdout)["packets"]
    p = next(p for p in pk[len(pk) // 2:] if "K" not in p["flags"] and int(p["size"]) > 3000)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copy(src, dst)
    with open(dst, "r+b") as f:
        f.seek(int(p["pos"]) + int(p["size"]) // 3)
        f.write(random.Random(1).randbytes(int(p["size"]) // 3))


# damage between keyframes: the keyframe check misses it, --deep-damage-check finds it
p = "scratch/verify-samples/party glitch between keyframes.mp4"
between_keyframes("samples/Family Album/birthday party.mp4", p)
v = {"path": p, "codec": "h264"}
for deep, want in ((False, False), (True, True)):
    reason = verify.damage(verify.command(v, deep))[0]
    ok = bool(reason) == want
    wrong += not ok
    print(f"{'ok ' if ok else 'BAD'}  {(reason or 'sound')[:50]:50}  {p}{' (deep)' if deep else ''}")
print(f"\n{wrong} unexpected" if wrong else "\nall as expected")
sys.exit(1 if wrong else 0)
