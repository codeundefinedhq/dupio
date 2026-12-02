"""Fingerprinting every video and image of a scan, through the cache."""

import os
import sys
import time

import filecache
import leadin
import verify
from fpcache import load_cache, prune_cache, save_cache
from media import CLIP_TOLERANCE, IMAGE_EXT, LEAD_MIN, VIDEO_EXT, _fingerprint_job, kf_max_gap, signature, timeline_for
from runtime import INTERRUPTED, MAX_WORKERS, PROGRESS, _worker_init, counted, note, plural, pmap_jobs, progress, stop_pool, warn
from similar import lead


def why_read(todo, cache, outdated):
    """How many of the files about to be read are read for each reason."""
    counts = {}
    for _, _, ap, _, need_fp, _, _ in todo:
        why = ("only for clips" if not need_fp
               else "cached by an older version" if ap in outdated
               else "new" if ap not in cache
               else "changed on disk")
        counts[why] = counts.get(why, 0) + 1
    return ", ".join(f"{n} {why}" for why, n in counts.items())


def fingerprint_all(root, args, listing):
    """Fingerprint every video and image under root (cached). Returns the readable
    videos, the readable images, and the videos to compare byte for byte instead."""
    kinds = VIDEO_EXT | IMAGE_EXT
    paths = [(s, p) for s, p in listing
             if os.path.splitext(p)[1].lower() in kinds]
    n_img = sum(os.path.splitext(p)[1].lower() in IMAGE_EXT for _, p in paths)
    note(f"Found {plural(len(paths) - n_img, 'video')} and {plural(n_img, 'image')}")
    cache = load_cache()
    want_dense = args.clips
    want_snd = args.clips and args.cropped_clips   # sound places cropped clips
    gap = kf_max_gap(CLIP_TOLERANCE)
    todo, ready, seen, unsure = [], [], set(), []
    changed, outdated, ctimes = set(), set(), {}
    for size, p in paths:
        ap = os.path.abspath(p)
        seen.add(ap)
        sig = signature(ap)
        ctimes[ap] = filecache.ctime(ap)
        hit = cache.get(ap)
        if hit and hit.get("sig") == sig and "ctime" not in hit:
            # cached before ctime was kept: taken as it is, once, and given its ctime
            hit = cache[ap] = dict(hit, ctime=ctimes[ap])
            changed.add(ap)
        # ctime too: an edit with its mtime set back (touch -r) reused a stale fingerprint
        if not (hit and hit.get("sig") == sig and hit.get("ctime") == ctimes[ap]):
            hit = None
        need_fp = hit is None
        is_video = os.path.splitext(p)[1].lower() in VIDEO_EXT
        # a video cached as unreadable (no "fp") has nothing more to read
        readable = hit is not None and bool(hit.get("fp"))
        need_dense = want_dense and is_video and (
            hit is None or (readable and timeline_for(hit, gap) is False))
        need_snd = want_snd and is_video and (hit is None or (readable and "snd" not in hit))
        if hit and is_video and readable and "off" not in hit["fp"]:
            unsure.append((size, p, ap, sig, need_dense, need_snd))
        elif need_fp or need_dense or need_snd:
            todo.append((size, p, ap, sig, need_fp, need_dense, need_snd))
        else:
            ready.append((size, p, ap, sig))
    if unsure:
        # fingerprints cached before frames were sampled after the lead-in (and
        # .ts seeks made exact): only files where that changes anything are read again
        def lead(item):
            p = item[2]
            if os.path.splitext(p)[1].lower() in verify.STREAM:
                return True
            # from the header for the MP4 family (~0.4 ms, no process), else one ffprobe
            off = leadin.offset(p)
            return LEAD_MIN <= off < cache[p]["fp"]["dur"] / 2
        step = counted("Checking cached videos", len(unsure), lambda p, _: lead(byp[p]))
        byp = {it[1]: it for it in unsure}
        flags = pmap_jobs(step, [it[1] for it in unsure], args.jobs)
        for (size, p, ap, sig, need_dense, need_snd), stale in zip(unsure, flags):
            if stale:
                outdated.add(ap)
                todo.append((size, p, ap, sig, True, want_dense, want_snd))
            else:
                cache[ap] = dict(cache[ap], fp=dict(cache[ap]["fp"], off=0.0))
                changed.add(ap)
                (todo.append((size, p, ap, sig, False, need_dense, need_snd)) if need_dense or need_snd
                 else ready.append((size, p, ap, sig)))
    if todo:
        note(f"Reading {plural(len(todo), 'file')}: {why_read(todo, cache, outdated)} "
             f"({len(paths) - len(todo)} taken from the cache)")
    elif paths:
        note("Nothing to read: every video and image is in the cache")

    unreadable = []
    if todo:
        from concurrent.futures import ProcessPoolExecutor
        cpus = args.jobs                         # cores to use (a quarter with --gentle)
        workers = min(cpus, len(todo), MAX_WORKERS)
        threads = max(1, cpus // workers)       # few files: let each decode wider
        from concurrent.futures import as_completed
        # biggest files first, so one huge video doesn't start last and run alone
        todo.sort(key=lambda t: -t[0])
        pool = ProcessPoolExecutor(max_workers=workers, initializer=_worker_init)
        saved_at = time.monotonic()
        try:
            futures = {pool.submit(_fingerprint_job, (
                ap, nf, nd, ns, threads, gap, None if nf else cache[ap]["fp"]["dur"])): item
                for item in todo for _, _, ap, _, nf, nd, ns in [item]}
            # take results as they finish, so everything done is cached even
            # if a slow file is still running when the scan is stopped
            for n, fut in enumerate(as_completed(futures), 1):
                res = fut.result()
                if PROGRESS:
                    progress("Reading videos and images", n, len(todo), futures[fut][1])
                else:
                    sys.stderr.write(f"\r  read {n}/{len(todo)}")
                    sys.stderr.flush()
                if res == INTERRUPTED:
                    raise KeyboardInterrupt
                size, p, ap, sig, need_fp, need_dense, need_snd = futures[fut]
                fp, dense, snd = res
                entry = cache.get(ap) if not need_fp else None
                entry = dict(entry) if entry else {"sig": sig, "ctime": ctimes[ap], "fp": fp}
                if need_snd:
                    entry["snd"] = snd
                if need_dense and dense is not None:
                    entry["kf"], entry["kf_full"] = dense
                    entry["kf_pts"] = True
                    entry["kf_gap"] = gap
                    entry.pop("dense", None)
                    entry.pop("dense_iv", None)
                cache[ap] = filecache.plain(entry)     # as it reads back next scan
                changed.add(ap)
                ready.append((size, p, ap, sig))
                if time.monotonic() - saved_at > filecache.CACHE_EVERY:
                    save_cache(cache, changed)  # a killed scan resumes from here
                    saved_at = time.monotonic()
        except KeyboardInterrupt:
            stop_pool(pool)
            save_cache(cache, changed)
            sys.stderr.write("\nStopped. What was read so far is kept for the next scan.\n")
            raise
        pool.shutdown()
        if not PROGRESS:
            sys.stderr.write("\n")
    gone = prune_cache(cache, root)
    pruned = len(gone)
    if todo or pruned or changed:
        save_cache(cache, changed, gone)
    if pruned:
        note(f"Forgot {plural(pruned, 'cached file')} that no longer exist{'s' if pruned == 1 else ''}")

    vids, imgs, bad_img = [], [], []
    # listing order, not the order fingerprints finished in: ties in matching
    # depend on it, and a cold scan must group like a rescan
    listed = {p: i for i, (_, p) in enumerate(paths)}
    ready.sort(key=lambda r: listed[r[1]])
    for size, p, ap, sig in ready:
        entry = cache.get(ap) or {}
        is_image = os.path.splitext(p)[1].lower() in IMAGE_EXT
        if not entry.get("fp") or not sig:
            if is_image:
                bad_img.append(p)
            else:
                unreadable.append(p)
            continue
        v = dict(entry["fp"], path=p, size=size, mtime=sig[1])
        if is_image:
            imgs.append(v)
            continue
        if want_dense:
            v["kf"] = timeline_for(entry, gap) or None
            v["kf_full"] = bool(entry.get("kf_full"))
            v["snd"] = entry.get("snd") if want_snd else None
        vids.append(v)
    for kind, bad in (("video", unreadable), ("image", bad_img)):
        if bad:
            warn(f"{plural(len(bad), kind)} can't be opened as {kind}, so only exact copies are found:")
            for p in sorted(bad):
                note(f"  {os.path.relpath(p, root)}")
    return vids, imgs, {os.path.abspath(p) for p in unreadable}
