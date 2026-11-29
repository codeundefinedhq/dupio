"""The plan (dedupe-plan.json) and report (dedupe-report.json) files."""

import json
import os

from exact import FULL_HASH, digest
from runtime import note, progress, warn

PLAN_VERSION = 2
READABLE_PLANS = (1, 2)
PLAN_FILE = "dedupe-plan.json"


def exact_groups(plan):
    """Plan-file groups for byte-identical copies, with a content hash per group
    so that applying the plan later can prove the files are still the ones that
    were compared."""
    groups = []
    for i, (size, keep, remove) in enumerate(plan, 1):
        h = (FULL_HASH.get(keep[0]) or digest(keep[0], size, partial=False)) if size else b""
        progress("Saving the plan", i, len(plan), keep[0])
        groups.append({"kind": "exact", "size": size, "hash": h.hex() if h else "",
                       "keep": [os.path.abspath(p) for p in keep],
                       "remove": [os.path.abspath(p) for p in remove]})
    return groups


REPORT_FILE = "dedupe-report.json"


def save_report(root, text):
    """Keep a copy of the --json report in the scanned folder. Written to a temp
    file and renamed, so a failed write never leaves a half-written report; a
    folder that can't be written to only costs a warning, not the scan."""
    path = os.path.join(os.path.abspath(root), REPORT_FILE)
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except OSError as e:
        try:
            os.remove(tmp)
        except OSError:
            pass
        warn(f"could not save the results to {path}: {e.strerror or e}")
        return
    note(f"Results saved to {path}")


def write_plan(path, root, groups, reclaimable):
    doc = {"tool": "dedupe.py", "version": PLAN_VERSION,
           "root": os.path.abspath(root),
           "reclaimable_bytes": reclaimable,
           "groups": groups}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=2)
        f.write("\n")
