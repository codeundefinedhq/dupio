"""Showing groups: text lines, links, tags, and the JSON report."""

import os
import sys

from media import AUDIO_MIN_CORR, signature
from runtime import human
from similar import safe_keep

def clock(sec):
    m, s = divmod(int(round(sec)), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def link(path, stream=sys.stderr):
    """Absolute path, as an OSC 8 hyperlink when `stream` is a terminal, so it is
    clickable even with spaces in it (iTerm2, Warp, VS Code, Ghostty, WezTerm)."""
    full = os.path.abspath(path)
    if not stream.isatty():
        return full
    from urllib.parse import quote
    return f"\033]8;;file://{quote(full)}\033\\{full}\033]8;;\033\\"


def describe(v):
    if v.get("image"):
        ext = os.path.splitext(v["path"])[1].lower().lstrip(".") or "?"
        return f"{v['w']}x{v['h']}  {ext}  {human(v['size'])}"
    kbps = v["size"] * 8 / v["dur"] / 1e3
    rate = f"{kbps / 1e3:.1f} Mb/s" if kbps >= 1000 else f"{kbps:.0f} kb/s"
    return (f"{v['w']}x{v['h']}  {v.get('codec', '?')}  {clock(v['dur'])}  "
            f"{human(v['size'])}  {rate}")


def tags(v, kept=False):
    t = [f"DAMAGED ({v['damage']})"] if v.get("damage") else []
    if kept and not v.get("damage") and not v.get("checked"):
        t.append("not checked")
    if v.get("mirrored"):
        t.append("mirrored")
    if v.get("cropped"):
        t.append("cropped")
    if v.get("at"):
        t.append(f"clip at {clock(v['at'][0])}-{clock(v['at'][1])}")
    if v.get("place"):
        t.append(f"at {clock(v['place'][0])}-{clock(v['place'][1])} of the shared footage")
    if v.get("corr") is not None:
        t.append(f"sound match {v['corr']:.2f}" if v["corr"] >= AUDIO_MIN_CORR
                 else "different soundtrack")
    return ("  " + ", ".join(t)) if t else ""


def video_doc(plan):
    """Plan-file groups for similar videos: per-file signatures, no shared hash."""
    out = []
    for keep, remove in plan:
        files = [keep] + remove
        # sharper clips, or a kept copy not proven sound: everything stays by default
        held = keep.get("hold") or not safe_keep(keep)
        out.append({
            "kind": "similar",
            "keep": [os.path.abspath(v["path"]) for v in (files if held else [keep])],
            "remove": [] if held else [os.path.abspath(v["path"]) for v in remove],
            "sig": {os.path.abspath(v["path"]): signature(v["path"]) for v in files},
        })
    return out


def exact_json(plan):
    return [{"kind": "exact", "size": s, "count": len(k) + len(r),
             "reclaimable": s * len(r), "keep": k, "remove": r}
            for s, k, r in plan]


def video_json(plan):
    return [{"kind": "similar", "media": "image" if k.get("image") else "video",
             "hold": bool(k.get("hold")), "overlap": bool(k.get("overlap")), "merged": False,
             "keep": k["path"], "keep_info": describe(k), "keep_size": k["size"],
             "keep_damage": k.get("damage"), "keep_checked": bool(k.get("checked")),
             "keep_place": k.get("place"),
             "remove": [{"path": v["path"], "distance": v["dist"],
                         "mirrored": v.get("mirrored", False),
                         "cropped": bool(v.get("cropped")),
                         "sharper": bool(v.get("sharper")),
                         "clip_at": v.get("at"), "sound": v.get("corr"),
                         "damage": v.get("damage"), "place": v.get("place"),
                         "size": v["size"], "info": describe(v)} for v in r],
             "reclaimable": sum(v["size"] for v in r)} for k, r in plan]


def video_print(plan):
    for keep, remove in plan:
        if keep.get("overlap"):
            print(f"\n== {1 + len(remove)} videos sharing part of their footage (all kept)")
            print(f"   keep    {link(keep['path'], sys.stdout)}   [{describe(keep)}]{tags(keep)}")
            for v in remove:
                print(f"   keep    {link(v['path'], sys.stdout)}   [{describe(v)}]{tags(v)}")
            continue
        if keep.get("hold"):
            print(f"\n== a video and {len(remove)} sharper clip"
                  f"{'' if len(remove) == 1 else 's'} of it (both kept)")
            print(f"   keep    {link(keep['path'], sys.stdout)}   [{describe(keep)}]{tags(keep, True)}")
            for v in remove:
                print(f"   keep    {link(v['path'], sys.stdout)}   [{describe(v)}]{tags(v)}  sharper")
            continue
        if not safe_keep(keep):
            print(f"\n== {1 + len(remove)} similar files, all kept: the copy that would "
                  f"stay is {'damaged' if keep.get('damage') else 'not checked'}")
            for v in [keep] + remove:
                print(f"   keep    {link(v['path'], sys.stdout)}   [{describe(v)}]{tags(v, v is keep)}")
            continue
        what = (f"a video and {len(remove)} clip{'' if len(remove) == 1 else 's'} of it"
                if any(v.get("at") for v in remove)
                else f"{1 + len(remove)} similar "
                     f"{'images' if keep.get('image') else 'videos'}")
        print(f"\n== {what} (reclaim {human(sum(v['size'] for v in remove))})")
        print(f"   keep    {link(keep['path'], sys.stdout)}   [{describe(keep)}]{tags(keep, True)}")
        for v in remove:
            print(f"   remove  {link(v['path'], sys.stdout)}   [{describe(v)}]{tags(v)}")
