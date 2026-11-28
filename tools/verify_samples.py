"""Runs the damage check on every video and image in samples/ and compares it
with what the folder says: Damaged/ must be flagged, everything else sound.
Usage: python3 tools/verify_samples.py   (after npm run samples)"""
import glob
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import media  # noqa: E402
import verify  # noqa: E402

wrong = 0
for p in sorted(glob.glob("samples/**/*.*", recursive=True)):
    ext = os.path.splitext(p)[1].lower()
    if ext not in media.VIDEO_EXT | media.IMAGE_EXT:
        continue
    v = {"path": p, "image": True} if ext in media.IMAGE_EXT else {"path": p, "codec": (media.probe(p) or {}).get("codec")}
    reason = verify.damage(verify.command(v))[0]
    ok = bool(reason) == (os.sep + "Damaged" + os.sep in p)
    wrong += not ok
    print(f"{'ok ' if ok else 'BAD'}  {(reason or 'sound')[:50]:50}  {p}")
print(f"\n{wrong} unexpected" if wrong else "\nall as expected")
sys.exit(1 if wrong else 0)
