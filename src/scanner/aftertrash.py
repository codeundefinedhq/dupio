"""After the Trash step: forget the trashed files in every per-file cache, and
take them out of the saved report and plan, so the results still on screen stay
valid without a rescan. See docs/architecture.md, "After the Trash"."""

import os

import filecache
import fpcache
from fpcache import save_cache
from plan import REPORT_FILE, load_pair, save_pair
from runtime import note, plural, warn

# every filecache.FileCache a scan writes; a trashed file's entries are dead weight
PER_FILE_CACHES = ("hashes", "verified", "clipchecks", "soundchecks", "framehashes", "mergefacts")


def forget_cached(gone):
    """Drop the trashed files from every per-file cache, with what other files' entries
    say about them; the files left keep their own results for the next scan."""
    if not gone:
        return
    if os.path.exists(fpcache.CACHE):
        save_cache({}, (), gone)
    for name in PER_FILE_CACHES:
        c = filecache.FileCache(fpcache.CACHE, name)
        if os.path.exists(c.file):
            c.forget(gone)
            c.save()


def _left(paths, gone):
    return [p for p in paths if os.path.abspath(p) not in gone]


def _shrink(g, pg, gone):
    """The report and plan group without the trashed files, or None when fewer
    than two files are left. A similar group whose lead file went is dropped
    too: the others were measured against it, not against each other."""
    if g["kind"] == "exact":
        left = _left(g["keep"] + g["remove"], gone)
        if len(left) < 2:
            return None
        keep = _left(g["keep"], gone) or left[:1]
        remove = [p for p in left if p not in keep]
        g = dict(g, keep=keep, remove=remove, count=len(left), reclaimable=g["size"] * len(remove))
    else:
        if os.path.abspath(g["keep"]) in gone:
            return None
        remove = [r for r in g["remove"] if os.path.abspath(r["path"]) not in gone]
        if not remove:
            return None
        g = dict(g, remove=remove, reclaimable=sum(r["size"] for r in remove))
    pg = {**pg, "keep": _left(pg["keep"], gone), "remove": _left(pg["remove"], gone)}
    if "sig" in pg:
        pg["sig"] = {p: s for p, s in pg["sig"].items() if p not in gone}
    return g, pg


def _counted(g):
    """What a group adds to reclaimable_bytes, as the scan sums it (similar.safe_keep)."""
    if g["kind"] == "exact":
        return g["reclaimable"]
    return 0 if g["hold"] or not g["keep_checked"] or g["keep_damage"] else g["reclaimable"]


def drop_trashed(plan_path, gone):
    """Take the trashed files out of the plan and the report beside it, group
    for group; groups left with one file go. Any doubt (unreadable or
    mismatched report) changes neither file and returns False: the app then
    asks for a rescan. True when both files are current."""
    if not gone:
        return True
    if not os.path.exists(os.path.join(os.path.dirname(os.path.abspath(plan_path)), REPORT_FILE)):
        return False        # the CLI's --text mode: no results on screen to keep
    try:
        plan, report, report_path = load_pair(plan_path)
    except ValueError as e:
        warn(f"results not updated, scan again: {e}")
        return False
    groups = report["groups"]

    kept, pkept, renum = [], [], {}
    for i, (g, pg) in enumerate(zip(groups, plan["groups"])):
        out = _shrink(g, pg, gone)
        if out:
            renum[i] = len(kept)
            kept.append(out[0])
            pkept.append(out[1])
    plan["groups"] = pkept
    plan["reclaimable_bytes"] = sum(g["size"] if g["kind"] == "exact" else g["sig"][p][0]
                                    for g in pkept for p in g["remove"])
    report["groups"] = kept
    report["reclaimable_bytes"] = sum(map(_counted, kept))
    if isinstance(report.get("ticks"), dict):
        report["ticks"] = {p: t for p, t in report["ticks"].items() if os.path.abspath(p) not in gone}
    folds = report.get("folds")
    if isinstance(folds, dict) and isinstance(folds.get("flip"), list):
        folds["flip"] = [renum[i] for i in folds["flip"] if i in renum]
    try:
        save_pair(plan_path, plan, report_path, report)
    except OSError as e:
        warn(f"results not updated, scan again: {e}")
        return False
    dropped = len(groups) - len(kept)
    note(f"Results updated: {plural(len(kept), 'group')} left"
         + (f", {plural(dropped, 'group')} with no duplicate left removed" if dropped else ""))
    return True
