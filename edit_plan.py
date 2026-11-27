#!/usr/bin/env python3
"""Move files the UI unticked from 'remove' to 'keep' in a dedupe plan.
Done in Python because the plan holds nanosecond mtimes that JavaScript numbers
would round. Usage: edit_plan.py PLAN.json EXPECTED_GROUPS < {"<group index>": [paths]}
Prints the number of files still to remove."""
import json, os, sys

path, expected = sys.argv[1], int(sys.argv[2])
keep_extra = json.load(sys.stdin)
with open(path, encoding="utf-8") as f:
    doc = json.load(f)
if len(doc["groups"]) != expected:
    sys.exit("plan file does not match this scan; scan again")

# every group stays (an emptied one just removes nothing), so the plan keeps
# lining up with the saved report group for group
for i, g in enumerate(doc["groups"]):
    keep = {os.path.abspath(p) for p in keep_extra.get(str(i), [])}
    g["keep"] += [p for p in g["remove"] if p in keep]
    g["remove"] = [p for p in g["remove"] if p not in keep]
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
