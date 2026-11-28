"""Runs the Trash step for real on two throwaway files in scratch/: the copy must
leave the folder, the keeper must stay. It leaves one 1.2 MB file in the Trash.
Usage: python3 tools/verify_trash.py"""
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SCANNER = os.path.join(ROOT, "src", "scanner", "dedupe.py")
os.makedirs(os.path.join(ROOT, "scratch"), exist_ok=True)
folder = tempfile.mkdtemp(prefix="trash-", dir=os.path.join(ROOT, "scratch"))
env = dict(os.environ, PYTHONUTF8="1",
           DEDUPE_CACHE=os.path.join(ROOT, "scratch", "cache-trash", "videos.marshal"))
names = ["keep me.bin", "keep me (copy) é.bin"]
data = os.urandom(1_300_000)
for name in names:
    with open(os.path.join(folder, name), "wb") as f:
        f.write(data)
subprocess.run([sys.executable, SCANNER, folder], env=env, check=True, capture_output=True)
r = subprocess.run([sys.executable, SCANNER, "--delete", os.path.join(folder, "dedupe-plan.json")],
                   env=env, capture_output=True, text=True, encoding="utf-8")
left = [n for n in names if os.path.exists(os.path.join(folder, n))]
shutil.rmtree(folder)
if r.returncode or left != names[:1]:
    sys.exit(f"{r.stderr}\nFAIL: left in the folder: {left}")
print("the copy went to the Trash, the keeper stayed")
