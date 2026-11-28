#!/usr/bin/env python3
"""List duplicate files under a directory (default: the current one).

Videos are matched by what they show, so re-encoded, resized, mirrored,
letterboxed or slightly trimmed copies count as duplicates too (needs ffmpeg;
fingerprints are cached in ~/.cache/dedupe). Images are matched byte for byte
first, then by what they show among what is left, so resized, recompressed,
converted (HEIC/JPEG/PNG/WebP) or mirrored copies are found too. Every other
file is matched byte for byte.

Byte-for-byte check, cheapest filter first:
  1. size          metadata only, no reads
  2. head+tail     128 KiB probe per surviving file
  3. full hash     BLAKE2b over the whole file
  4. byte compare  confirms every reported group, so false positives are impossible

A scan changes nothing: it prints the plan as JSON (--text for readable text),
saves that JSON as dedupe-report.json in the scanned folder, and writes the
plan for --delete to dedupe-plan.json beside it; --delete FOLDER applies that
saved plan (after one confirmation) instead of scanning again.
Deleting is a separate step -- --delete -- which re-verifies every file first.

In a terminal it runs interactively by default (-l to just list): you pick which
folder to keep for each group, and the answer is remembered
per *set of folders*: once you choose X over Y, every later X-vs-Y group is
resolved the same way without asking. A group spanning X, Y and Z is a different
set, so it is asked separately -- and then remembered on its own.
"""

import argparse
import json
import os
import sys
from collections import defaultdict

import filecache
import exact
import fpcache
import runtime
from choose import select
from exact import SKIP_DIRS, cached_digest, confirm_cached, regroup, walk
from library import fingerprint_all
from media import CLIP_EXACT_MIN, CLIP_MIN, CLIP_TOLERANCE, IMAGE_DISTANCE, IMAGE_DISTANCE_MAX, VIDEO_EXT
from naming import POLICIES, auto_junk
from pipeline import image_select, video_select
from plan import PLAN_FILE, exact_groups, save_report, write_plan
from present import video_doc, video_json, video_print
from runtime import NUMPY_MISSING, counted, human, pmap, shutil_which
from similar import safe_keep
from trashing import apply_plan

def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root", nargs="?", default=".", help="directory to scan (default: .)")
    ap.add_argument("--min-size", type=float, default=1, metavar="MB",
                    help="ignore files (other than videos and images) smaller than this "
                         "many megabytes; fractions are fine (0.5 = 512 KB). Default 1; "
                         "0 includes empty files.")
    ap.add_argument("--jobs", type=int, default=os.cpu_count() or 4, metavar="N",
                    help="videos and images read at once (default: every core, "
                         f"{os.cpu_count() or 4} here); lower it to keep the machine responsive")
    ap.add_argument("--io-threads", type=int, default=runtime.IO_THREADS, metavar="N",
                    help=f"files read at once while hashing and comparing (default "
                         f"{runtime.IO_THREADS}); use 1 for a spinning hard disk")
    ap.add_argument("--types", default="video,image,other", metavar="LIST",
                    help="which files to scan, comma-separated: video, image, other "
                         "(default: all three)")
    ap.add_argument("--min-video-size", type=float, default=1, metavar="MB",
                    help="ignore videos smaller than this many megabytes (default 1)")
    ap.add_argument("--min-image-size", type=float, default=100, metavar="KB",
                    help="ignore images smaller than this many kilobytes (default 100)")
    ap.add_argument("--all", action="store_true",
                    help="scan everything: dotfiles, dot-directories, and "
                         f"{', '.join(sorted(SKIP_DIRS))} (all skipped by default, "
                         "since files there are duplicated by design)")
    ap.add_argument("-l", "--list", action="store_true",
                    help="just list duplicates; don't ask which folder to keep "
                         "(automatic when stdin is not a terminal)")
    ap.add_argument("--rule-depth", type=int, default=1, metavar="N",
                    help="how broadly a remembered answer applies. Default 1 = the "
                         "top-level folder, covering every file nested anywhere beneath "
                         "it (the widest useful setting). Higher N narrows it to deeper "
                         "folders; 0 narrows it to each file's exact folder.")
    ap.add_argument("--delete", nargs="?", const="", metavar="PLAN.json",
                    help=f"delete the copies marked 'remove'. With no argument, the "
                         f"ones decided in this run (asks once to confirm); with a plan "
                         f"file, the ones already reviewed in it. Every file's hash is "
                         f"re-verified first.")
    ap.add_argument("--no-auto-junk", action="store_true",
                    help="don't auto-drop copies whose names match the built-in junk "
                         "patterns when a real name exists in the same group")
    ap.add_argument("--by-name", action="store_true",
                    help="ignore folders entirely: in every group keep the file with "
                         "the most English-looking name, wherever it lives")
    ap.add_argument("--same-folder", choices=("e", "n", "o", "ask"), default="e",
                    metavar="RULE",
                    help="how to resolve duplicates sharing a folder, where no folder "
                         "choice exists: e=keep the most English-looking name "
                         "(default), n=shortest, o=oldest, ask=one question each")
    ap.add_argument("--no-auto-kin", action="store_true",
                    help="don't auto-keep the family-named file when a pair of "
                         "same-folder copies has exactly one")
    ap.add_argument("--ask-every", action="store_true",
                    help="don't reuse answers; confirm every group individually")
    ap.add_argument("--fast", action="store_true",
                    help="trust the hash, skip the byte-for-byte confirmation")
    ap.add_argument("--clips", action="store_true",
                    help="also find videos that are a clip cut out of a longer "
                         "video. Reads only each video's keyframes (a full picture "
                         "every few seconds); later scans use the cache")
    ap.add_argument("--cropped-clips", action="store_true",
                    help="with --clips, also find clips cropped or reframed from a longer video "
                         "(off-centre, 9:16, square), placed by their sound. Slower: both videos are "
                         "decoded for every clip the pictures did not place")
    ap.add_argument("--deep-damage-check", action="store_true",
                    help="decode every frame of each similar copy about to be kept when "
                         "checking it for damage, not only the keyframes of h264/HEVC "
                         "(MP4, MOV, MKV): finds damage between keyframes. Much slower "
                         "(about 30x on those files); cached per file")
    ap.add_argument("--clip-tolerance", type=float, default=CLIP_TOLERANCE,
                    metavar="SEC",
                    help=f"--clips: how far apart in time a clip's picture and the "
                         f"long video's picture may be and still be compared "
                         f"(default {CLIP_TOLERANCE:g}). Raise it for videos with "
                         f"rare keyframes (screen recordings); lower is stricter. "
                         f"A video whose keyframes are on average more than twice "
                         f"this apart is read in full instead (slow, cached), and so is a "
                         f"video of {CLIP_MIN:g} s or more with fewer than {CLIP_EXACT_MIN} keyframes")
    ap.add_argument("--video-distance", type=int, default=12, metavar="BITS",
                    help="how different two video frames may be and still match, in "
                         "bits out of 63 (default 12). Lower is stricter.")
    ap.add_argument("--image-distance", type=int, default=IMAGE_DISTANCE,
                    metavar="BITS",
                    help=f"how different two images may be and still match, in bits "
                         f"out of 63 (default {IMAGE_DISTANCE}, at most "
                         f"{IMAGE_DISTANCE_MAX}). Lower is stricter; burst shots of "
                         f"one scene can fall within it, so review image groups")
    ap.add_argument("--text", action="store_true",
                    help="print readable text instead of JSON, and save no "
                         "dedupe-report.json (JSON is the default)")
    args = ap.parse_args()
    # interactive by default, but only where there's a terminal to ask on
    args.interactive = not args.list and sys.stdin.isatty()
    runtime.IO_THREADS = max(1, args.io_threads)
    args.jobs = max(1, args.jobs)
    args.types = {t.strip() for t in args.types.split(",") if t.strip()}
    if not args.types or args.types - {"video", "image", "other"}:
        sys.exit("--types takes video, image and/or other, e.g. --types video,image")
    args.min_bytes = int(args.min_size * 1024 * 1024)
    args.min_video_bytes = int(args.min_video_size * 1024 * 1024)
    args.min_image_bytes = int(args.min_image_size * 1024)
    args.json = not args.text           # JSON is the default output

    def note(msg):
        print(msg, file=sys.stderr)

    # "--delete DIR" means the directory to scan, not a plan file: --delete takes
    # an optional argument, so a trailing path lands on it instead of on root.
    if args.delete and os.path.isdir(args.delete):
        saved = os.path.join(os.path.abspath(args.delete), PLAN_FILE)
        if os.path.isfile(saved):              # the folder's own saved plan
            apply_plan(saved, True, note)
            return
        if args.root == ".":
            args.root = args.delete
        args.delete = ""                       # no plan there: scan it, then delete

    if args.delete:                # --delete PLAN.json: no scan needed
        if not os.path.isfile(args.delete):
            sys.exit(f"no such plan file: {args.delete}")
        apply_plan(args.delete, False, note)   # a named plan was already reviewed
        return

    if not os.path.isdir(args.root):
        sys.exit(f"not a directory: {args.root}")

    if not (0.5 <= args.clip_tolerance <= 300):
        sys.exit("--clip-tolerance must be between 0.5 and 300 seconds")
    if not 0 <= args.video_distance <= 32:
        sys.exit("--video-distance must be between 0 and 32")
    if not 0 <= args.image_distance <= IMAGE_DISTANCE_MAX:
        sys.exit(f"--image-distance must be between 0 and {IMAGE_DISTANCE_MAX}")

    # Videos are compared by what they show, images byte for byte and then by what
    # they show, other files byte for byte. Without ffmpeg every file gets only the
    # byte-for-byte check.
    # one walk, shared by the media step and the byte-for-byte step: a second
    # walk lstat()s every file again (about 1 s per 120k files, more on a slow drive)
    listing = list(walk(args.root, args))
    vids, imgs, by_bytes = [], [], set()
    video_on = bool(shutil_which("ffmpeg") and shutil_which("ffprobe"))
    if video_on and NUMPY_MISSING:
        # checked before reading anything, so a scan never runs for minutes
        # and then fails at the matching step
        sys.exit(f"matching similar videos and images needs numpy 2 ({NUMPY_MISSING}): "
                 f"{sys.executable} -m pip install numpy")
    if video_on:
        vids, imgs, by_bytes = fingerprint_all(args.root, args, note, listing)
    else:
        note("ffmpeg not found: videos and images are only matched byte for byte "
             "(brew install ffmpeg to match re-encoded copies too)")
        if args.clips:
            sys.exit("--clips needs ffmpeg and ffprobe: brew install ffmpeg")

    def exact_candidate(size, path):
        if not video_on or size == 0:
            return True                 # empty files: identical by definition
        if os.path.splitext(path)[1].lower() not in VIDEO_EXT:
            return True
        return os.path.abspath(path) in by_bytes   # unreadable as video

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
    if empty:
        note(f"stage 1  {len(empty[0][1])} empty files (identical by definition)")
    note(f"stage 1  {total} files -> {sum(len(g[1]) for g in groups)} size collisions")

    try:
        if groups:
            # stage 2 -- head+tail probe
            n = sum(len(g[1]) for g in groups)
            groups = regroup(groups, counted("Quick check (head + tail)", n,
                                             lambda p, s: cached_digest(p, s, partial=True)))
            note(f"stage 2  after 128 KiB probe -> {sum(len(g[1]) for g in groups)} candidates")

        if groups:
            # stage 3 -- full hash
            n = sum(len(g[1]) for g in groups)
            groups = regroup(groups, counted("Hashing whole files", n,
                                             lambda p, s: cached_digest(p, s, partial=False)))
            note(f"stage 3  after full hash -> {sum(len(g[1]) for g in groups)} candidates")

            # stage 4 -- byte-for-byte
            if not args.fast:
                todo4 = groups
                step = counted("Comparing byte for byte", len(todo4),
                               lambda paths, size: confirm_cached(size, paths))
                groups = [g for res in pmap(lambda sp: step(sp[1], sp[0]), todo4) for g in res]
                note(f"stage 4  byte-compared -> {len(groups)} confirmed groups")
    finally:
        exact.HASHES.prune(args.root)
        exact.HASHES.save()       # kept even on a Cancel

    groups += empty
    groups.sort(key=lambda g: g[0] * (len(g[1]) - 1), reverse=True)
    for _, paths in groups:
        paths.sort()

    # A plan is [(size, keep[], remove[])]. Non-interactively, keep the first path.
    quit_ = False
    if not groups:
        plan = []
    elif args.interactive:
        plan, quit_ = select(groups, args.root, note, args.ask_every, args.rule_depth,
                             args.no_auto_kin, args.same_folder, args.by_name,
                             args.no_auto_junk)
    else:
        # Not a terminal (or -l): nobody to ask, so apply the automatic rules --
        # junk names lose, then the naming policy decides. Deterministic, and the
        # same answer the interactive run would reach without a folder preference.
        plan = []
        for size, paths in groups:
            keep = (None if args.no_auto_junk else auto_junk(paths)) \
                or min(paths, key=POLICIES[args.same_folder
                                           if args.same_folder != "ask" else "e"])
            plan.append((size, [keep], [p for p in paths if p != keep]))

    vplan, vfound = [], 0
    if video_on and not quit_:
        vplan, vfound, quit_ = video_select(vids, args, note)
    if video_on and not quit_:
        iplan, ifound = image_select(imgs, groups, plan, args, note)
        vplan += iplan
        vfound += ifound

    if not plan and not vplan:
        note("nothing selected" if groups or vfound else "no duplicates")
        return

    exact_doc = exact_groups(plan)
    reclaimable = (sum(size * len(remove) for size, _, remove in plan) +
                   sum(v["size"] for k, remove in vplan
                       if not k.get("hold") and safe_keep(k) for v in remove))
    plan_path = os.path.join(os.path.abspath(args.root), PLAN_FILE)
    write_plan(plan_path, args.root, exact_doc + video_doc(vplan), reclaimable, note)

    if args.json:
        text = json.dumps({
            "root": os.path.abspath(args.root),
            "files_scanned": total + len(vids),
            "groups": [{"kind": "exact", "size": s, "count": len(k) + len(r),
                        "reclaimable": s * len(r), "keep": k, "remove": r}
                       for s, k, r in plan] + video_json(vplan),
            "reclaimable_bytes": reclaimable,
        }, indent=2) + "\n"
        sys.stdout.write(text)
        save_report(args.root, text, note)
    else:
        for size, keep, remove in plan:
            n = len(keep) + len(remove)
            print(f"\n== {n} copies x {human(size)} (reclaim {human(size * len(remove))})")
            for p in keep:
                print(f"   keep    {p}")
            for p in remove:
                print(f"   remove  {p}")
        video_print(vplan)

    note(f"\n---\ngroups      : {len(plan) + len(vplan)}")
    note(f"reclaimable : {human(reclaimable)}")

    if args.delete == "":          # --delete with no plan file: apply what we just decided
        apply_plan(plan_path, True, note)      # decided just now -- confirm once
    else:
        note(f"nothing changed. To carry it out: "
             f"python3 src/scanner/dedupe.py --delete {plan_path}")


if __name__ == "__main__":
    code = 0
    try:
        main()
    except KeyboardInterrupt:
        import signal
        signal.signal(signal.SIGINT, signal.SIG_IGN)    # a second Ctrl-C: still exit quietly
        code = 130
    # Exit without freeing every fingerprint one by one: for a big library that
    # teardown alone takes seconds, after a scan or a Cancel. Everything that
    # needs saving is written and closed by now.
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)
