#!/usr/bin/env python3
"""Find duplicate files under a folder: the scanner behind the Dupio app.

Videos and images are matched by what they show, so re-encoded, resized,
converted, mirrored or trimmed copies count as duplicates too (needs ffmpeg and
numpy 2); every other file is matched byte for byte (size, then a head+tail
probe, then a full hash, then a byte compare, so a false match is impossible).
Fingerprints are cached in $DEDUPE_CACHE (default ~/.cache/dedupe).

A scan changes nothing. It prints its report as JSON (--text for readable
text), saves it as dedupe-report.json in the scanned folder, and writes the plan
for the Trash step to dedupe-plan.json beside it. The options are the app's.

  --delete PLAN.json   moves the copies the plan marks to the Trash (Recycle Bin
                       on Windows), where they can be restored. Every file is checked
                       against the scan first; a file that changed is skipped.
"""

import argparse
import json
import os
import sys
import time
from collections import defaultdict

import filecache
import exact
import fpcache
import runtime
from exact import SKIP_DIRS, cached_digest, confirm_cached, regroup, walk
from library import fingerprint_all
from media import IMAGE_DISTANCE, IMAGE_DISTANCE_MAX, VIDEO_EXT
from naming import POLICIES, auto_junk
from pipeline import image_select, video_select
from platforms import lower_priority, utf8_streams
from plan import PLAN_FILE, exact_groups, save_report, write_plan
from present import exact_json, video_doc, video_json, video_print
from runtime import (NUMPY_MISSING, PROGRESS, counted, crash_line, found_groups, human, note, plan_steps, plural,
                     pmap, shutil_which, begin_step, warn)
from similar import safe_keep
from merge import merge_groups, preview_groups
from trashing import apply_plan

def scan_steps(args, media, videos, images):
    """The scan's steps for these options, in the order they run; each phase that can
    take minutes is a step of its own, so the count keeps moving."""
    clips = videos and args.clips
    return (["Listing files"] + ["Reading videos and images"] * media
            + ["Quick check (head + tail)", "Hashing whole files", "Comparing byte for byte"]
            + ["Matching similar videos", "Checking kept copies for damage"] * videos
            + ["Indexing keyframes", "Voting for clips", "Checking clips at exact times",
               "Placing clips to the frame"] * clips
            + ["Placing clips by their sound"] * (clips and args.cropped_clips)
            + ["Matching similar images", "Checking kept images for damage"] * images
            + ["Saving the plan"])


def main():
    utf8_streams()
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root", nargs="?", default=".", help="folder to scan (default: .)")
    ap.add_argument("--types", default="video,image,other", metavar="LIST",
                    help="which files to scan, comma-separated: video, image, other "
                         "(default: all three)")
    ap.add_argument("--min-video-size", type=float, default=1, metavar="MB",
                    help="skip videos smaller than this many megabytes (default 1)")
    ap.add_argument("--min-image-size", type=float, default=100, metavar="KB",
                    help="skip images smaller than this many kilobytes (default 100)")
    ap.add_argument("--min-size", type=float, default=1, metavar="MB",
                    help="skip other files smaller than this many megabytes (default 1; "
                         "0 includes empty files)")
    ap.add_argument("--video-distance", type=int, default=12, metavar="BITS",
                    help="video strictness: how different two frames may be and still "
                         "match, 0-32 bits (default 12). Lower is stricter.")
    ap.add_argument("--image-distance", type=int, default=IMAGE_DISTANCE, metavar="BITS",
                    help=f"image strictness: how different two images may be and still "
                         f"match, 0-{IMAGE_DISTANCE_MAX} bits (default {IMAGE_DISTANCE}). "
                         f"Lower is stricter.")
    ap.add_argument("--same-folder", choices=("e", "n", "o"), default="e", metavar="RULE",
                    help="which copy to keep when copies share a folder: e=most readable "
                         "name (default), n=shortest name, o=oldest")
    ap.add_argument("--gentle", action="store_true",
                    help="use a quarter of the cores at low priority, to keep the computer "
                         "responsive (the app's High performance turned off)")
    ap.add_argument("--clips", action="store_true",
                    help="also find videos that are a clip cut out of a longer video. "
                         "Slower: reads each video's keyframes")
    ap.add_argument("--cropped-clips", action="store_true",
                    help="with --clips, also find clips cropped or reframed from a longer "
                         "video (off-centre, 9:16, square), placed by their sound. Slower still")
    ap.add_argument("--deep-damage-check", action="store_true",
                    help="check every frame of each copy about to be kept for damage, not "
                         "only its keyframes. Much slower (about 30x on MP4, MOV, MKV)")
    ap.add_argument("--all", action="store_true",
                    help="include hidden files: dotfiles and "
                         f"{', '.join(sorted(SKIP_DIRS))}")
    ap.add_argument("--text", action="store_true",
                    help="print readable text instead of JSON, and save no dedupe-report.json")
    ap.add_argument("--delete", metavar="PLAN.json",
                    help="move the copies a saved plan marks to the Trash, after checking "
                         "each file against the scan; nothing is scanned")
    ap.add_argument("--merge", metavar="PLAN.json",
                    help="join each group of videos sharing footage (--groups) into one "
                         "re-encoded video beside its first (or --into); the parts are kept; nothing is scanned")
    ap.add_argument("--groups", default="",
                    help="with --merge: group numbers from 1, comma-separated, as listed")
    ap.add_argument("--into", action="append", default=[], metavar="N=FOLDER",
                    help="with --merge: put group N's merged video in FOLDER instead of beside its "
                         "first part; repeat for more groups")
    ap.add_argument("--preview", action="store_true",
                    help="with --merge: print what each merge would make, and merge nothing")
    args = ap.parse_args()
    cores = os.cpu_count() or 4
    args.jobs = max(2, cores // 4) if args.gentle else cores
    runtime.IO_THREADS = 2 if args.gentle else runtime.IO_THREADS
    if args.gentle:
        lower_priority()            # the worker processes inherit it
    args.types = {t.strip() for t in args.types.split(",") if t.strip()}
    if not args.types or args.types - {"video", "image", "other"}:
        sys.exit("--types takes video, image and/or other, e.g. --types video,image")
    if min(args.min_size, args.min_video_size, args.min_image_size) < 0:
        sys.exit("sizes cannot be negative")
    if args.cropped_clips and not args.clips:
        sys.exit("--cropped-clips works with --clips: add --clips")
    args.min_bytes = int(args.min_size * 1024 * 1024)
    args.min_video_bytes = int(args.min_video_size * 1024 * 1024)
    args.min_image_bytes = int(args.min_image_size * 1024)
    args.json = not args.text           # JSON is the default output

    if args.merge is not None:      # merging videos that share footage: no scan
        try:
            wanted = [int(x) - 1 for x in args.groups.split(",") if x.strip()]
            into = {int(n) - 1: folder for n, _, folder in (x.partition("=") for x in args.into)}
            result = (preview_groups if args.preview else merge_groups)(args.merge, wanted, into)
        except ValueError as e:
            sys.exit(f"cannot merge: {e}")
        if args.json:
            print(json.dumps(result))
        return

    if args.delete is not None:     # the Trash step: no scan
        if not os.path.isfile(args.delete):
            sys.exit(f"no such plan file: {args.delete}")
        updated = apply_plan(args.delete)
        if args.json:
            print(json.dumps({"results_updated": updated}))
        return

    if not os.path.isdir(args.root):
        sys.exit(f"not a directory: {args.root}")

    if not 0 <= args.video_distance <= 32:
        sys.exit("--video-distance must be between 0 and 32")
    if not 0 <= args.image_distance <= IMAGE_DISTANCE_MAX:
        sys.exit(f"--image-distance must be between 0 and {IMAGE_DISTANCE_MAX}")

    started = time.monotonic()
    note(f"Scanning {os.path.abspath(args.root)}")

    # Videos are compared by what they show, images byte for byte and then by what
    # they show, other files byte for byte. Without ffmpeg every file gets only the
    # byte-for-byte check.
    # one walk, shared by the media step and the byte-for-byte step: a second
    # walk lstat()s every file again (about 1 s per 120k files, more on a slow drive)
    video_on = bool(shutil_which("ffmpeg") and shutil_which("ffprobe"))
    media = video_on and bool(args.types & {"video", "image"})
    videos = video_on and "video" in args.types
    plan_steps(scan_steps(args, media, videos, video_on and "image" in args.types))
    begin_step("Listing files")
    listing = list(walk(args.root, args))
    vids, imgs, by_bytes = [], [], set()
    if video_on and NUMPY_MISSING:
        # checked before reading anything, so a scan never runs for minutes
        # and then fails at the matching step
        sys.exit(f"matching similar videos and images needs numpy 2 ({NUMPY_MISSING}): "
                 f"{sys.executable} -m pip install numpy")
    if video_on:
        begin_step("Reading videos and images")
        vids, imgs, by_bytes = fingerprint_all(args.root, args, listing)
    else:
        warn("ffmpeg not found, so videos and images are only matched byte for byte "
             "(install ffmpeg to match re-encoded copies too)")
        if args.clips:
            sys.exit("--clips needs ffmpeg and ffprobe: install ffmpeg")

    def exact_candidate(size, path):
        if not video_on or size == 0:
            return True                 # empty files: identical by definition
        if os.path.splitext(path)[1].lower() not in VIDEO_EXT:
            return True
        return os.path.abspath(path) in by_bytes   # unreadable as video

    begin_step("Quick check (head + tail)")
    exact.HASHES = filecache.FileCache(fpcache.CACHE, "hashes")
    # stage 1 -- size
    by_size = defaultdict(list)
    total = 0
    for size, path in listing:
        if not exact_candidate(size, path):
            continue
        total += 1
        by_size[size].append(path)
    groups = [(s, ps) for s, ps in by_size.items() if len(ps) > 1]
    # zero-byte files are trivially identical -- no point reading them
    empty = [(s, ps) for s, ps in groups if s == 0]
    groups = [(s, ps) for s, ps in groups if s > 0]
    note(f"Looking for identical files among {plural(total, 'file')}")
    if empty:
        note(f"  {plural(len(empty[0][1]), 'empty file')}")
    note(f"  same size as another file: {sum(len(g[1]) for g in groups)}")

    try:
        if groups:
            # stage 2 -- head+tail probe
            n = sum(len(g[1]) for g in groups)
            groups = regroup(groups, counted("Quick check (head + tail)", n,
                                             lambda p, s: cached_digest(p, s, partial=True)))
            note(f"  same start and end too: {sum(len(g[1]) for g in groups)}")

        begin_step("Hashing whole files")
        if groups:
            # stage 3 -- full hash
            n = sum(len(g[1]) for g in groups)
            groups = regroup(groups, counted("Hashing whole files", n,
                                             lambda p, s: cached_digest(p, s, partial=False)))
            note(f"  same content too: {sum(len(g[1]) for g in groups)}")
        begin_step("Comparing byte for byte")
        if groups:
            # stage 4 -- byte-for-byte
            step = counted("Comparing byte for byte", len(groups),
                           lambda paths, size: confirm_cached(size, paths))
            groups = [g for res in pmap(lambda sp: step(sp[1], sp[0]), groups) for g in res]
            note(f"  confirmed byte for byte: {plural(len(groups), 'set')} of identical files")
    finally:
        exact.HASHES.prune(args.root)
        exact.HASHES.save()       # kept even on a Cancel

    groups += empty
    groups.sort(key=lambda g: g[0] * (len(g[1]) - 1), reverse=True)
    for _, paths in groups:
        paths.sort()

    # A plan is [(size, keep[], remove[])]: junk names lose, then the naming rule decides
    plan = []
    for size, paths in groups:
        keep = auto_junk(paths) or min(paths, key=POLICIES[args.same_folder])
        plan.append((size, [keep], [p for p in paths if p != keep]))
    found_groups(exact_json(plan))

    vplan, vfound = [], 0
    if video_on:
        vplan, vfound = video_select(vids, args)
        iplan, ifound = image_select(imgs, groups, plan, args)
        vplan += iplan
        vfound += ifound

    def done(result):
        note(f"Done in {max(1, round(time.monotonic() - started))} s: {result}. No files were changed.")

    if not plan and not vplan:
        done("duplicates found, but none to list" if groups or vfound else "no duplicates")
        return

    exact_doc = exact_groups(plan)
    reclaimable = (sum(size * len(remove) for size, _, remove in plan) +
                   sum(v["size"] for k, remove in vplan
                       if not k.get("hold") and safe_keep(k) for v in remove))
    begin_step("Saving the plan")
    plan_path = os.path.join(os.path.abspath(args.root), PLAN_FILE)
    write_plan(plan_path, args.root, exact_doc + video_doc(vplan), reclaimable)

    if args.json:
        text = json.dumps({
            "root": os.path.abspath(args.root),
            "files_scanned": total + len(vids),
            "groups": exact_json(plan) + video_json(vplan),
            "reclaimable_bytes": reclaimable,
        }, indent=2) + "\n"
        sys.stdout.write(text)
        save_report(args.root, text)
    else:
        for size, keep, remove in plan:
            n = len(keep) + len(remove)
            print(f"\n== {n} copies x {human(size)} (reclaim {human(size * len(remove))})")
            for p in keep:
                print(f"   keep    {p}")
            for p in remove:
                print(f"   remove  {p}")
        video_print(vplan)

    done(f"{plural(len(plan) + len(vplan), 'group')}, {human(reclaimable)} can be freed")
    if not PROGRESS:            # the app has its own Trash button
        note(f"To move the marked copies to the Trash: "
             f"python3 src/scanner/dedupe.py --delete {plan_path}")

if __name__ == "__main__":
    code = 0
    try:
        main()
    except KeyboardInterrupt:
        import signal
        signal.signal(signal.SIGINT, signal.SIG_IGN)    # a second Ctrl-C: still exit quietly
        code = 130
    except Exception as e:
        import traceback
        traceback.print_exc()               # for a bug report
        note(crash_line(e, any(a.startswith("--del") for a in sys.argv)))
        code = 1
    # Exit without freeing every fingerprint one by one: for a big library that
    # teardown alone takes seconds, after a scan or a Cancel. Everything that
    # needs saving is written and closed by now.
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)
