"""The Trash step: re-verify every file, then move it to the Trash (recycle.py)."""

import json
import os
import sys

import fpcache
from exact import digest
from fpcache import save_cache
from media import signature
from plan import READABLE_PLANS
from recycle import trash
from runtime import human

def apply_plan(path, note):
    """Carry out a saved plan. Every file is re-verified against the hash recorded
    at scan time; anything that changed, moved or vanished is skipped, not guessed.
    """
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError) as e:
        sys.exit(f"cannot read plan: {e}")
    if doc.get("tool") != "dedupe.py" or doc.get("version") not in READABLE_PLANS:
        sys.exit(f"not a dedupe.py plan (v{'/v'.join(map(str, READABLE_PLANS))}): {path}")

    groups = doc["groups"]
    n_files = sum(len(g["remove"]) for g in groups)
    total = doc.get("reclaimable_bytes", 0)
    sys.stderr.write(f"\nplan: {path}\n"
                     f"  {len(groups)} groups, {n_files} files to trash, "
                     f"{human(total)} reclaimable\n")
    def matches(p, size, want):
        """True if p is still exactly the file that was scanned."""
        try:
            if os.path.getsize(p) != size:
                return False
        except OSError:
            return False
        if not want:                      # empty file: size is the whole story
            return size == 0
        got = digest(p, size, partial=False)
        return got is not None and got.hex() == want

    doomed, freed_of = [], {}
    skipped = missing = 0
    for g in groups:
        if not g["remove"]:
            continue                      # nothing chosen for the Trash here
        # a group may keep nothing (the app's "Trash all"): then there is no
        # keeper to check against, and each file is still verified on its own
        wipe = not g["keep"]
        if g.get("kind") == "similar":
            # different bytes by design, so no shared hash: each file must still
            # be exactly the one that was looked at (size, mtime, inode)
            sig = g["sig"]
            keeper = next((k for k in g["keep"]
                           if sig.get(k) and signature(k) == sig[k]), None)
            if keeper is None and not wipe:
                note(f"skip group: the copy to keep is missing or changed "
                     f"({g['keep'][:1]})")
                skipped += len(g["remove"])
                continue
            for p in g["remove"]:
                if not os.path.exists(p):
                    missing += 1
                    continue
                if keeper and os.path.samefile(p, keeper):
                    continue
                if not sig.get(p) or signature(p) != sig[p]:
                    note(f"skip {p}: changed since the plan was made")
                    skipped += 1
                    continue
                doomed.append(p)
                freed_of[p] = sig[p][0]
            continue
        size, want = g["size"], g["hash"]
        keeper = next((k for k in g["keep"] if matches(k, size, want)), None)
        if keeper is None and not wipe:
            note(f"skip group: no surviving copy matches the plan ({g['keep'][:1]})")
            skipped += len(g["remove"])
            continue
        for p in g["remove"]:
            if not os.path.exists(p):
                missing += 1
                continue
            if keeper and os.path.samefile(p, keeper):
                continue                  # same inode already -- nothing to free
            if not matches(p, size, want):
                note(f"skip {p}: changed since the plan was made")
                skipped += 1
                continue
            doomed.append(p)
            freed_of[p] = size

    trashed = trash(doomed)
    # a trashed file's fingerprint is no longer needed; files still on disk
    # (skipped or failed) keep theirs
    gone = [os.path.abspath(p) for p in trashed if not os.path.exists(p)]
    if gone and os.path.exists(fpcache.CACHE):
        save_cache({}, (), gone)
    freed = sum(freed_of[p] for p in trashed)
    skipped += len(doomed) - len(trashed)
    sys.stderr.write(f"\nmoved {len(trashed)} files to the Trash, "
                     f"reclaimed {human(freed)}\n")
    if missing:
        sys.stderr.write(f"{missing} already gone\n")
    if skipped:
        sys.stderr.write(f"{skipped} skipped (changed, unreadable, or unverified)\n")
