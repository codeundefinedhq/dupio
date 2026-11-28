"""The video and image steps of a scan, from fingerprints to groups."""

import os

import verify
import fpcache
from choose import select_clips, select_videos
from clips import find_clips
from runtime import progress
from similar import group_images, group_similar, image_match, video_distance

def damage_check(args):
    """check(files) -> {path: reason} for lead() and find_clips, over --jobs."""
    def check(vs):
        try:
            return verify.check(vs, fpcache.CACHE, args.jobs, progress, args.deep_damage_check)
        except verify.Interrupted:
            raise KeyboardInterrupt
    return check


def video_select(vids, args, note):
    """Decide what to remove among similar videos (and clips with --clips).
    Returns ([(keep_video, [remove_videos])], number of groups found, quit?)."""
    check = damage_check(args)
    groups = (group_similar(vids, args.video_distance, args.jobs, check)
              if len(vids) > 1 else [])
    note(f"videos   {len(groups)} groups of similar videos")
    maxd = args.video_distance
    plan, quit_ = select_videos(groups, args.root, args.interactive,
                                lambda a, b: video_distance(a, b, maxd))
    n_groups = len(groups)

    if args.clips and not quit_:
        removed = {v["path"] for _, r in plan for v in r}
        # a copy about to be removed is never searched as a clip, but a clip found
        # inside it belongs to the copy that stays (its group's keeper)
        stays = {v["path"]: (k["path"], bool(v.get("mirrored"))) for k, r in plan for v in r}
        found, held, overlapping = find_clips(vids, args.video_distance,
                                              args.clip_tolerance, args.jobs, check, stays,
                                              args.cropped_clips)
        clip_groups = [(k, c) for k, c in found if k["path"] not in removed]
        note(f"videos   {sum(len(c) for _, c in clip_groups)} clips found inside "
             f"{len(clip_groups)} longer video{'' if len(clip_groups) == 1 else 's'}")
        sharper = sum(len(c) for _, c in held)
        if sharper:
            note(f"videos   {sharper} more clip{'' if sharper == 1 else 's'} kept: "
                 f"a better copy (resolution or bitrate) than the full video they come from")
        plan += select_clips(clip_groups, args.root, args.interactive)
        if overlapping:
            note(f"videos   {len(overlapping)} pair{'' if len(overlapping) == 1 else 's'} "
                 f"of videos sharing part of their footage (both kept)")
        # listed with nothing to remove: both copies stay unless the user picks
        plan += held + overlapping
        n_groups += len(clip_groups) + len(held) + len(overlapping)
    return plan, n_groups, quit_


def image_select(imgs, exact_groups_found, exact_plan, args, note):
    """Similar images among what the byte-for-byte step leaves: one copy per
    identical set (its keeper, or the first path if no choice was made), so a
    decision taken there is never reopened here.
    Returns ([(keep_image, [remove_images])], number of groups found)."""
    rep = {}
    for _, keep, remove in exact_plan:
        for p in keep + remove:
            rep[os.path.abspath(p)] = os.path.abspath(keep[0])
    for _, paths in exact_groups_found:
        for p in paths:
            rep.setdefault(os.path.abspath(p), os.path.abspath(paths[0]))
    pool = [v for v in imgs
            if rep.get(os.path.abspath(v["path"]), os.path.abspath(v["path"]))
            == os.path.abspath(v["path"])]
    maxd = args.image_distance
    groups = group_images(pool, maxd, damage_check(args)) if len(pool) > 1 else []
    note(f"images   {len(groups)} groups of similar images")
    plan, _ = select_videos(groups, args.root, args.interactive,
                            lambda a, b: image_match(a, b, maxd), "images")
    return plan, len(groups)
