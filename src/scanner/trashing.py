"""The Trash step: re-verify every file, then move it to the Trash (recycle.py)."""

import json
import os
import sys

from aftertrash import drop_trashed, forget_cached
import fpcache
import verify
from exact import digest
from media import IMAGE_EXT, signature
from plan import READABLE_PLANS
from recycle import trash
from runtime import human, note, plural, warn

def apply_plan(path):
    """Carry out a saved plan. Every file is re-verified against the hash recorded
    at scan time; anything that changed, moved or vanished is skipped, not guessed.
    True when the saved results beside the plan are still current (aftertrash.py)."""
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
    note(f"Moving {plural(n_files, 'file')} to the Trash ({human(total)}), checking each one first")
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
                warn(f"skipped a group: the copy to keep is missing or changed: "
                     f"{', '.join(g['keep'][:1])}")
                skipped += len(g["remove"])
                continue
            # mtime can be set back after an edit (touch -r): the damage cache is keyed
            # by ctime too, so a keeper edited since its check is read again here
            why = keeper and verify.changed_damage(keeper, os.path.splitext(keeper)[1].lower() in IMAGE_EXT,
                                                   fpcache.CACHE)
            if why:
                warn(f"skipped a group: the copy to keep changed since the scan and is not sound ({why}): {keeper}")
                skipped += len(g["remove"])
                continue
            for p in g["remove"]:
                if not os.path.exists(p):
                    missing += 1
                    continue
                if keeper and os.path.samefile(p, keeper):
                    continue
                if not sig.get(p) or signature(p) != sig[p]:
                    warn(f"skipped {p}: changed since the scan")
                    skipped += 1
                    continue
                doomed.append(p)
                freed_of[p] = sig[p][0]
            continue
        size, want = g["size"], g["hash"]
        keeper = next((k for k in g["keep"] if matches(k, size, want)), None)
        if keeper is None and not wipe:
            warn(f"skipped a group: no copy to keep is unchanged: {', '.join(g['keep'][:1])}")
            skipped += len(g["remove"])
            continue
        for p in g["remove"]:
            if not os.path.exists(p):
                missing += 1
                continue
            if keeper and os.path.samefile(p, keeper):
                continue                  # same inode already -- nothing to free
            if not matches(p, size, want):
                warn(f"skipped {p}: changed since the scan")
                skipped += 1
                continue
            doomed.append(p)
            freed_of[p] = size

    trashed = trash(doomed)
    # files still on disk (skipped or failed) keep their cache entries and results
    gone = sorted({os.path.abspath(p) for p in trashed if not os.path.exists(p)})
    forget_cached(gone)
    updated = drop_trashed(path, set(gone))
    freed = sum(freed_of[p] for p in trashed)
    skipped += len(doomed) - len(trashed)
    note(f"Moved {plural(len(trashed), 'file')} to the Trash, freed {human(freed)}")
    if missing:
        note(f"Already gone: {missing}")
    if skipped:
        warn(f"{plural(skipped, 'file')} skipped (changed, unreadable, or unverified)")
    return updated
