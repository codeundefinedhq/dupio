"""The video and image steps of a scan, from fingerprints to groups."""

import os

import verify
import fpcache
from clips import find_clips
from media import CLIP_TOLERANCE
from present import video_json
from runtime import begin_step, found_groups, note, plural, progress
from similar import group_images, group_similar

def damage_check(args):
    """check(files) -> {path: reason} for lead() and find_clips, over args.jobs processes."""
    def check(vs):
        try:
            return verify.check(vs, fpcache.CACHE, args.jobs, progress, args.deep_damage_check)
        except verify.Interrupted:
            raise KeyboardInterrupt
    return check


def video_select(vids, args):
    """Decide what to remove among similar videos (and clips with --clips): the
    best copy of each group stays. Returns ([(keep_video, [remove_videos])], groups found)."""
    check = damage_check(args)
    begin_step("Matching similar videos")
    groups = (group_similar(vids, args.video_distance, args.jobs, check)
              if len(vids) > 1 else [])
    note(f"Similar videos: {plural(len(groups), 'group')}")
    plan = [(g[0], g[1:]) for g in groups]
    found_groups(video_json(plan))
    n_groups = len(groups)

    if args.clips:
        begin_step("Finding clips")
        removed = {v["path"] for _, r in plan for v in r}
        # a copy about to be removed is never searched as a clip, but a clip found
        # inside it belongs to the copy that stays (its group's keeper)
        stays = {v["path"]: (k["path"], bool(v.get("mirrored"))) for k, r in plan for v in r}
        found, held, overlapping = find_clips(vids, args.video_distance,
                                              CLIP_TOLERANCE, args.jobs, check, stays,
                                              args.cropped_clips)
        clip_groups = [(k, c) for k, c in found if k["path"] not in removed]
        note(f"Clips: {sum(len(c) for _, c in clip_groups)} found inside "
             f"{plural(len(clip_groups), 'longer video')}")
        sharper = sum(len(c) for _, c in held)
        if sharper:
            note(f"  {plural(sharper, 'more clip')} kept: better quality than the full video")
        plan += clip_groups
        if overlapping:
            note(f"Shared footage: {plural(len(overlapping), 'pair')} of videos (both kept)")
        # listed with nothing to remove: both copies stay unless the user picks
        plan += held + overlapping
        found_groups(video_json(clip_groups + held + overlapping))
        n_groups += len(clip_groups) + len(held) + len(overlapping)
    return plan, n_groups


def image_select(imgs, exact_groups_found, exact_plan, args):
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
    begin_step("Matching similar images")
    groups = group_images(pool, maxd, damage_check(args)) if len(pool) > 1 else []
    note(f"Similar images: {plural(len(groups), 'group')}")
    found_groups(video_json([(g[0], g[1:]) for g in groups]))
    return [(g[0], g[1:]) for g in groups], len(groups)
