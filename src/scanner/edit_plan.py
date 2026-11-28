#!/usr/bin/env python3
"""Apply the app's choices to a dedupe plan: for each group, which files stay
and which go to the Trash. The suggested keeper may go too, and a group may
keep nothing. Done in Python because the plan holds nanosecond mtimes that
JavaScript numbers would round.
Usage: edit_plan.py PLAN.json EXPECTED_GROUPS < {"<group index>": {"keep": [...], "remove": [...]}}
Prints the number of files to trash."""
import json, os, sys

from platforms import utf8_streams

utf8_streams()

path, expected = sys.argv[1], int(sys.argv[2])
choice = json.load(sys.stdin)
with open(path, encoding="utf-8") as f:
    doc = json.load(f)
if len(doc["groups"]) != expected:
    sys.exit("plan file does not match this scan; scan again")

# every group stays (an emptied one just removes nothing), so the plan keeps
# lining up with the saved report group for group
for i, g in enumerate(doc["groups"]):
    c = choice.get(str(i))
    if c is None:
        continue
    keep = [os.path.abspath(p) for p in c.get("keep", [])]
    remove = [os.path.abspath(p) for p in c.get("remove", [])]
    if set(keep) | set(remove) != set(g["keep"]) | set(g["remove"]) or set(keep) & set(remove):
        sys.exit(f"group {i}: the files sent don't match the plan; scan again")
    g["keep"], g["remove"] = keep, remove
groups = doc["groups"]
doc["reclaimable_bytes"] = sum(
    g["size"] if g["kind"] == "exact" else g["sig"][p][0]
    for g in groups for p in g["remove"])

tmp = path + ".tmp"
with open(tmp, "w", encoding="utf-8") as f:
    json.dump(doc, f, indent=2)
    f.write("\n")
os.replace(tmp, path)
print(sum(len(g["remove"]) for g in groups))
