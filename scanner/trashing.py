"""The Trash step: re-verify every file, then move it to the macOS Trash."""

import json
import os
import subprocess
import sys

import fpcache
from choose import sane_tty
from exact import digest
from fpcache import save_cache
from media import signature
from plan import READABLE_PLANS
from runtime import human

def trash(paths):
    """Move files to the Trash instead of unlinking them, so anything the rules
    got wrong can be dragged back out. Returns the paths actually trashed.

    Finder is asked in one batch (fast, and gives a working "Put Back"); if that
    is unavailable, fall back to moving the file into ~/.Trash by hand.
    """
    if not paths:
        return []
    done = []
    if sys.platform == "darwin":
        for chunk in (paths[i:i + 100] for i in range(0, len(paths), 100)):
            items = ", ".join('POSIX file "%s"' % p.replace('\\', '\\\\').replace('"', '\\"')
                              for p in chunk)
            script = f'tell application "Finder" to delete every item of {{{items}}}'
            try:
                r = subprocess.run(["osascript", "-e", script],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                   stdin=subprocess.DEVNULL, timeout=300)
                if r.returncode == 0:
                    done += [p for p in chunk if not os.path.exists(p)]
                    continue
            except (OSError, subprocess.TimeoutExpired):
                pass
            done += _trash_by_hand(chunk)
    else:
        done += _trash_by_hand(paths)
    return done


def _trash_by_hand(paths):
    """Last resort: rename into ~/.Trash, keeping names unique."""
    home_trash = os.path.expanduser("~/.Trash")
    done = []
    for p in paths:
        try:
            os.makedirs(home_trash, exist_ok=True)
            base = os.path.basename(p)
            dest = os.path.join(home_trash, base)
            stem, ext = os.path.splitext(base)
            n = 1
            while os.path.exists(dest):
                dest = os.path.join(home_trash, f"{stem} {n}{ext}")
                n += 1
            os.rename(p, dest)          # same volume only
            done.append(p)
        except OSError as e:
            print(f"cannot trash {p}: {e}", file=sys.stderr)
    return done


def apply_plan(path, ask_first, note):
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
    if ask_first and sys.stdin.isatty():
        sane_tty()
        sys.stderr.write(f"Move these {n_files} files to the Trash? [yes/no] > ")
        sys.stderr.flush()
        if sys.stdin.readline().strip().lower() not in ("y", "yes"):
            sys.exit("aborted")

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
