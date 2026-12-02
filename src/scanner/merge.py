"""Merging a group of videos that share footage into one video: each part lined
up to the frame at its join, then re-encoded into one file beside the first.
The parts are never touched. See docs/scanner.md, "Merging videos that share footage"."""

import functools
import json
import math
import os
import re
import subprocess

import numpy as np

import filecache
import fpcache
import scancache
import verify
from media import MATCH, bars, signature, timed_frames
from plan import load_pair, save_pair
from recycle import trash
from present import describe
from runtime import _run, note, picturehash, plural, progress, shutil_which, warn

ALIGN_SPAN = 3.0       # seconds of frames each side of a join compared to line it up
ALIGN_TOL = 5.0        # seconds the scan's place may be off (media.CLIP_TOLERANCE)
JOIN_MARGIN = ALIGN_SPAN + 1.0  # seconds a better part's join sits inside the shared stretch
LENGTH_SLACK = 0.5     # seconds the merged video may differ from the parts it was made of
MAXD = 12              # picture distance for a matching frame (the --video-distance default)
H264 = ["-c:v", "libx264", "-crf", "18", "-preset", "medium", "-pix_fmt", "yuv420p"]
# 10-bit: HDR squeezed into 8 bits bands in skies and shadows. hvc1: QuickTime and
# Photos refuse HEVC tagged hev1, ffmpeg's default
HEVC10 = ["-c:v", "libx265", "-crf", "20", "-preset", "medium", "-pix_fmt", "yuv420p10le",
          "-tag:v", "hvc1", "-x265-params", "log-level=error"]
TO_SDR = "out_transfer=bt709:out_primaries=bt709:out_color_matrix=bt709"
HDR_TAGS = {"HLG": ("arib-std-b67", "bt2020", "bt2020nc"), "PQ": ("smpte2084", "bt2020", "bt2020nc")}
LAYOUTS = ((2, "stereo", "192k"), (6, "5.1", "384k"), (8, "7.1", "512k"))   # channels, layout, AAC rate
RATE_STEP = 1.5     # a part's bitrate counts as higher only this many times above another's
# use_metadata_tags: without it the .mp4 drops an iPhone's place, make and model
# (com.apple.quicktime.*); the brand keys it would copy as tags are blanked
MUX = ["-movflags", "+faststart+use_metadata_tags", "-metadata", "major_brand=", "-metadata", "minor_version=",
       "-metadata", "compatible_brands="]
HDR = {"smpte2084": "PQ", "arib-std-b67": "HLG"}   # ffprobe's color_transfer


class MergeFailed(Exception):
    pass


class FolderRefused(MergeFailed):
    """The folder asked for (--into) is missing or not writable."""


_facts_cache = None


def facts(path):
    """_probe(), kept in mergefacts.marshal per file state: a preview and its merge
    probe each part once. The field is a digest of this module, so a fact added to
    _probe() is never missing from an answer cached before it."""
    global _facts_cache
    code = scancache.key(("merge.py",), ())
    if code is None:
        return _probe(path)
    if _facts_cache is None:
        _facts_cache = filecache.FileCache(fpcache.CACHE, "mergefacts")
    st, field = filecache.state(path), "facts|" + code
    hit = _facts_cache.get(path, field, st)
    if hit is not filecache.MISSING:
        return dict(hit, colour=tuple(hit["colour"]))
    got = _probe(path)
    _facts_cache.put(path, field, got, st)
    _facts_cache.save()
    return got


def _probe(path):
    """Display size (pixel shape and rotation applied), frame rate, colour, range,
    interlacing, audio, length and recording date of one video."""
    r = _run(["ffprobe", "-v", "error", "-show_entries",
              "stream=codec_type,width,height,sample_aspect_ratio,avg_frame_rate,field_order,channels,pix_fmt,"
              "color_transfer,color_primaries,color_space,color_range"
              ":stream_side_data=rotation:stream_tags=rotate:format=duration:format_tags=creation_time",
              "-of", "json", path], 60)
    if r is None or r.returncode != 0:
        raise MergeFailed(f"cannot read {path}")
    try:
        doc = json.loads(r.stdout)
        st = next(s for s in doc["streams"] if s.get("codec_type") == "video")
        w, h = int(st["width"]), int(st["height"])
        sx, sy = (st.get("sample_aspect_ratio") or "1:1").split(":")
        if int(sx) > 0 and int(sy) > 0:
            w = round(w * int(sx) / int(sy))   # a DVD's 720x576 at 64:45 plays 1024 wide
        rot = next((s["rotation"] for s in st.get("side_data_list") or [] if "rotation" in s),
                   (st.get("tags") or {}).get("rotate", 0))
        if round(float(rot)) % 180 == 90:
            w, h = h, w
        num, den = (st.get("avg_frame_rate") or "0/1").split("/")
        fps = float(num) / float(den) if float(den) else 0.0
        return {"w": w, "h": h, "fps": fps if 1 <= fps <= 240 else 30.0,
                "colour": (st.get("color_transfer"), st.get("color_primaries"), st.get("color_space")),
                "full_range": st.get("color_range") == "pc",
                "bits": int(m.group(1)) if (m := re.search(r"p(\d+)", st.get("pix_fmt") or "")) else 8,
                "interlaced": st.get("field_order") in ("tt", "bb", "tb", "bt"),
                "audio": any(s.get("codec_type") == "audio" for s in doc["streams"]),
                "channels": max((int(s.get("channels") or 0) for s in doc["streams"] if s.get("codec_type") == "audio"),
                                default=0),
                "dur": float(doc["format"]["duration"]),
                "created": (doc["format"].get("tags") or {}).get("creation_time")}
    except (ValueError, KeyError, TypeError, StopIteration) as e:
        raise MergeFailed(f"cannot read {path}: {e}") from e


def _hashed(path, span):
    """(times, [hash, mirror hash] rows) of every frame in span (start, seconds)."""
    got = timed_frames(path, 1, False, span)
    hs = picturehash.hashes([px for _, px in got], bars([px for _, px in got])) if got else []
    keep = [k for k, h in enumerate(hs) if h is not None]
    return (np.array([got[k][0] for k in keep]),
            np.array([hs[k] for k in keep], np.uint64).reshape(-1, 2))


def best_offset(ta, ha, tb, hb, rough, mirrored, tol=ALIGN_TOL):
    """o such that a's frame at t shows b's frame at t - o, picked among the frame
    pairs within tol of `rough`: fewest misses, then lowest mean distance; None
    when no offset matches MATCH of a's frames."""
    if len(ta) < 3 or not len(tb):
        return None
    best = None
    for o in np.unique(np.round(ta[:, None] - tb[None, :], 3)):
        if abs(o - rough) > tol:
            continue
        k = np.clip(np.searchsorted(tb, ta - o - 0.02), 0, len(tb) - 1)
        near = np.abs(tb[k] - (ta - o)) <= 0.02
        ds = np.where(near, np.bitwise_count(ha[:, 0] ^ hb[k, int(mirrored)]), MAXD + 1)
        score = (int((ds > MAXD).sum()), float(np.minimum(ds, MAXD + 1).mean()))
        if score[0] <= (1 - MATCH) * len(ta) and (best is None or score < best[0]):
            best = (score, float(o))
    return None if best is None else best[1]


def _runs(parts, durs, rank):
    """[[index, start, end]] on the timeline: at each moment the best-ranked part
    with footage there; a tie stays with the part playing, then the earliest."""
    ends = [p[0] + d for p, d in zip(parts, durs)]
    pts = sorted({p[0] for p in parts} | set(ends))
    runs = []
    for a, b in zip(pts, pts[1:]):
        here = [i for i in range(len(parts)) if parts[i][0] <= a and ends[i] >= b]
        if not here:
            raise MergeFailed(f"no part has the footage at {a:.0f}-{b:.0f} s")
        prev = runs[-1][0] if runs else None
        best = max(here, key=lambda i: (rank[i], i == prev, -parts[i][0], -i))
        if best == prev:
            runs[-1][2] = b
        else:
            runs.append([best, a, b])
    return runs


def _cuts(runs, parts, durs, rank):
    """Where each run hands over, on the timeline: a better part takes over JOIN_MARGIN
    inside the stretch both have (frames on both sides to line up); equal parts, or a
    stretch too short for that, mid-way."""
    cuts = []
    for k, ((a, s0, s1), (b, t0, t1)) in enumerate(zip(runs, runs[1:])):
        lo, hi = max(parts[a][0], parts[b][0], s0), min(parts[a][0] + durs[a], parts[b][0] + durs[b], t1)
        if rank[a] == rank[b] or hi - lo < 2 * JOIN_MARGIN:
            cuts.append((lo + hi) / 2)
        else:
            cuts.append(min(max(s1, lo + JOIN_MARGIN), hi - JOIN_MARGIN))
    return cuts


def segments(parts, durs, align, rank=None):
    """([(index, local start, local end)] playing one after another to cover the
    timeline once, {index: start in the merged video}). parts: [(start on the
    timeline, mirrored)]; rank: a sortable quality per part, the best one plays
    wherever it has footage; align(i, j, cut, rough): j's start in i's time, to
    the frame, near i's time `cut`. A part never played is placed by the timeline."""
    rank = rank or [0] * len(parts)
    runs = _runs(parts, durs, rank)
    while True:                 # a run shorter than its two joins' margins is dropped
        cuts = _cuts(runs, parts, durs, rank)
        edges = [runs[0][1]] + cuts + [runs[-1][2]]
        short = next((k for k in range(len(runs)) if edges[k + 1] - edges[k] < 0.5), None)
        if short is None:
            break
        del runs[short]
        if 0 < short < len(runs) and runs[short - 1][0] == runs[short][0]:
            runs[short - 1][2] = runs.pop(short)[2]
        for (a, _, e), nxt in zip(runs, runs[1:]):
            if nxt[1] > e:      # a gap left by the dropped run: the next part starts earlier
                nxt[1] = max(e, parts[nxt[0]][0])
    true = {runs[0][0]: parts[runs[0][0]][0]}       # each part's start on the timeline, lined up
    out = [[runs[0][0], 0.0, None]]
    for (a, _, _), (b, _, _), cut in zip(runs, runs[1:], cuts):
        rough = parts[b][0] - true[a]
        off = align(a, b, cut - true[a], rough)
        if off is None:
            raise MergeFailed(f"could not line up part {b + 1} with part {a + 1}")
        out[-1][2] = cut - true[a]
        true.setdefault(b, true[a] + off)
        out.append([b, cut - true[a] - off, None])
    out[-1][2] = durs[out[-1][0]]
    pos, t = {}, 0.0
    for i, a, b in out:
        pos.setdefault(i, t - a)
        t += b - a
    played = out[0][0]
    for i in range(len(parts)):
        pos.setdefault(i, pos[played] + parts[i][0] - true[played])
    return [tuple(x) for x in out], pos


def _cached_hashed(cache, path, span):
    """_hashed(), kept in framehashes.marshal per file state and span: a merge tried
    again (cancelled, or its encode failed) reads no join's frames twice."""
    st, field = filecache.state(path), f"span|{span[0]:.3f}|{span[1]:.3f}"
    hit = cache.get(path, field, st)
    if hit is not filecache.MISSING:
        return np.array(hit[0], float), np.array(hit[1], np.uint64).reshape(-1, 2)
    t, h = _hashed(path, span)
    if len(t):          # nothing read (ffmpeg failed) is read again next time
        cache.put(path, field, [t.tolist(), h.tolist()], st)
    return t, h


def _aligner(paths, mirrored, cache):
    def align(i, j, cut, rough):
        ta, ha = _cached_hashed(cache, paths[i], (max(0.0, cut - ALIGN_SPAN), 2 * ALIGN_SPAN))
        lo = max(0.0, cut - rough - ALIGN_SPAN - ALIGN_TOL)
        tb, hb = _cached_hashed(cache, paths[j], (lo, 2 * (ALIGN_SPAN + ALIGN_TOL)))
        return best_offset(ta, ha, tb, hb, rough, mirrored[i] != mirrored[j])
    return align


def hdr(info):
    """"PQ", "HLG" or None: the HDR kind of one video."""
    return HDR.get(info["colour"][0] or "")


@functools.cache
def _ffmpeg_help(topic):
    """ffmpeg -h topic (encoder=NAME, filter=NAME); "" when ffmpeg cannot answer."""
    r = _run(["ffmpeg", "-hide_banner", "-h", topic], 30)
    return r.stdout.decode(errors="replace") if r is not None and r.returncode == 0 else ""


def form(info, segs):
    """What the merged video keeps: the best any part used has. {"hdr": colour tags
    or None, "deep": 10-bit, "layout": (sound layout, AAC rate)}. HDR when a part is
    HDR (HLG when kinds mix: Apple devices play it natively), 10-bit when a part is,
    the widest sound. Without libx265, or without colour management where parts must
    be converted, it falls back to 8-bit SDR, and lost() names what each part lost."""
    used = [info[i] for i in sorted({i for i, _, _ in segs})]
    hevc = "Encoder libx265" in _ffmpeg_help("encoder=libx265")
    kinds = {hdr(x) for x in used} - {None}
    tags = HDR_TAGS["HLG" if "HLG" in kinds else "PQ"] if kinds and hevc else None
    if tags and any(x["colour"] != tags for x in used) and not _manages_colour():
        tags = None
    ch = max((x["channels"] for x in used if x["audio"]), default=0)
    layout = next(((name, rate) for n, name, rate in LAYOUTS if ch <= n), LAYOUTS[-1][1:])
    return {"hdr": tags, "deep": bool(tags) or (hevc and any(x["bits"] > 8 for x in used)), "layout": layout}


def _manages_colour():
    # only a scale filter with colour management (its `intent` option) maps between
    # HDR and SDR; without it the converted stretches come out washed out (tested, ffmpeg 8.1)
    return "intent" in _ffmpeg_help("filter=scale")


def output(info, segs):
    """(width, height, fps, sound) of the merged video: the largest part used, even sizes."""
    w = max(info[i]["w"] for i, _, _ in segs)
    h = max(info[i]["h"] for i, _, _ in segs)
    return (w + w % 2, h + h % 2, max(info[i]["fps"] for i, _, _ in segs),
            any(info[i]["audio"] for i, _, _ in segs))


def _convert(info, segs, f):
    """The scale options turning each part used into the merged video's colour."""
    conv, needs = {}, False
    for i in sorted({i for i, _, _ in segs}):
        x = info[i]
        if f["hdr"]:
            if x["colour"] != f["hdr"]:
                conv[i] = f":{_assumed(x)}out_transfer={f['hdr'][0]}:out_primaries=bt2020:out_color_matrix=bt2020nc:out_range=tv"
                needs = True
        elif hdr(x) or x["colour"][1] == "bt2020":
            conv[i], needs = ":" + TO_SDR + ":out_range=tv", True
        elif _tagged(x) or x["full_range"]:
            # an untagged part is left as it is: ffmpeg would read it as BT.601 and shift an HD one
            conv[i] = ":out_color_matrix=bt709:out_range=tv"
    if needs and not _manages_colour():
        raise MergeFailed("a part is HDR and this ffmpeg cannot convert HDR colours: update ffmpeg")
    return conv


def _assumed(x):
    """An untagged SDR part's colour as players take it: BT.709 from 720 lines, BT.601 below."""
    if _tagged(x):
        return ""
    return ("in_transfer=bt709:in_primaries=bt709:in_color_matrix=bt709:" if x["h"] >= 720
            else "in_transfer=bt709:in_primaries=smpte170m:in_color_matrix=bt601:")


def _tagged(info):
    return info["colour"][2] not in (None, "unknown")


def command(paths, info, segs, mirrored, out):
    """The one ffmpeg run that re-encodes the segments into `out`."""
    w, h, fps, sound = output(info, segs)
    f = form(info, segs)
    conv = _convert(info, segs, f)
    layout, rate = f["layout"]
    tags = f["hdr"] or (("bt709",) * 3 if conv or f["deep"] else None)
    # set on the frames too: ffmpeg writes the frames' own colour, not -color_trc and
    # the rest, so a converted SDR result came out with no transfer or primaries
    stamp = f"setparams=color_trc={tags[0]}:color_primaries={tags[1]}:colorspace={tags[2]}:range=tv," if tags else ""
    args, chains, n = ["ffmpeg", "-nostdin", "-v", "error", "-y"], [], 0
    for k, (i, a, b) in enumerate(segs):
        # no -ss from a part's start: in an FLV whose streams start a little after 0,
        # `-ss 0` landed 1.5 s in, and the merged video lost its start
        args += (["-ss", f"{a:.3f}"] if a > 0 else []) + ["-t", f"{b - a:.3f}", "-i", paths[i]]
        v = n
        n += 1
        flip = "hflip," if mirrored[i] else ""
        weave = "bwdif=mode=send_frame," if info[i]["interlaced"] else ""   # the output is progressive
        # reset_sar: without it a DVD part's 64:45 pixels came out square, the picture squashed
        chains.append(f"[{v}:v:0]{weave}{flip}scale={w}:{h}:force_original_aspect_ratio=decrease:reset_sar=1"
                      f"{conv.get(i, '')},"
                      f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps:.3f},{stamp}"
                      f"format={'yuv420p10le' if f['deep'] else 'yuv420p'}[v{k}]")
        if sound:
            if info[i]["audio"]:
                src = f"[{v}:a:0]"
            else:
                args += ["-f", "lavfi", "-t", f"{b - a:.3f}", "-i", f"anullsrc=r=48000:cl={layout}"]
                src = f"[{n}:a]"
                n += 1
            chains.append(f"{src}aresample=48000,aformat=channel_layouts={layout}[a{k}]")
    joined = "".join(f"[v{k}]" + (f"[a{k}]" if sound else "") for k in range(len(segs)))
    chains.append(f"{joined}concat=n={len(segs)}:v=1:a={int(sound)}[v]" + ("[a]" if sound else ""))
    args += ["-filter_complex", ";".join(chains), "-map", "[v]"] + (["-map", "[a]"] if sound else [])
    video = HEVC10 if f["deep"] else H264
    if tags:        # else ffmpeg tags it as the first part, whatever the others were
        video = video + ["-color_trc", tags[0], "-color_primaries", tags[1], "-colorspace", tags[2], "-color_range", "tv"]
    # ffmpeg copies the first input's tags but never its creation_time: Photos would
    # file the merged video under the day it was made
    born = info[segs[0][0]]["created"]
    return args + video + ["-c:a", "aac", "-b:a", rate] + MUX + (["-metadata", f"creation_time={born}"] if born else []) + \
        ["-progress", "pipe:1", "-nostats", out]


def _encode(cmd, total, phase, out):
    p = subprocess.Popen([shutil_which("ffmpeg") or "ffmpeg"] + cmd[1:], stdin=subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    assert p.stdout is not None and p.stderr is not None
    for line in p.stdout:
        m = re.match(r"out_time_us=(\d+)", line)
        if m:
            progress(phase, min(round(total), int(m.group(1)) // 1000000), round(total), out)
    err = p.stderr.read()
    if p.wait():
        raise MergeFailed(f"ffmpeg stopped: {err.strip().splitlines()[-1] if err.strip() else p.returncode}")


def writable(folder):
    """Refuse a folder asked for (--into) that is missing or not writable."""
    if folder is not None and not (os.path.isdir(folder) and os.access(folder, os.W_OK)):
        raise FolderRefused(f"cannot write into {folder}")


def target(first, folder=None):
    """A new file named after `first` in `folder` (default: beside it):
    "<name> (merged).mp4", numbered if taken."""
    base = os.path.join(folder or os.path.dirname(first), os.path.splitext(os.path.basename(first))[0] + " (merged)")
    k, out = 1, base + ".mp4"
    while os.path.exists(out) or os.path.exists(out + ".part.mp4"):
        k += 1
        out = f"{base} {k}.mp4"
    return out


def quality(info, damaged, rate_tier):
    """Sortable, the better part higher: sound (not damaged), then more pixels, HDR,
    more bits, a clearly higher frame rate (24-30, 48-60, 100+), then a clearly higher
    bitrate (tiers()): copies of one encode differ by a few percent, and ranking by the
    bitrate itself moved every join off mid-way."""
    return (not damaged, info["w"] * info["h"], bool(hdr(info)), info["bits"],
            int(math.log2(max(info["fps"], 20) / 20)), rate_tier)


def tiers(values, step=RATE_STEP):
    """Each value's tier: a value counts as higher only `step` times above the lowest
    of the tier below, so values a few percent apart always share one."""
    out, tier, base = [0] * len(values), -1, 0.0
    for k in sorted(range(len(values)), key=values.__getitem__):
        if tier < 0 or values[k] > base * step:
            tier, base = tier + 1, values[k]
        out[k] = tier
    return out


def _parts(g, pg):
    """(paths, facts, mirrored relative to the merged video, timeline places, damage,
    quality) of one overlap group, each part checked against the scan and for damage."""
    files = [(os.path.abspath(g["keep"]), g["keep_place"], False)] + \
        [(os.path.abspath(r["path"]), r["place"], r["mirrored"]) for r in g["remove"]]
    for p, _, _ in files:
        if not pg["sig"].get(p) or signature(p) != pg["sig"][p]:
            raise MergeFailed(f"{p} changed or went missing since the scan")
    paths = [p for p, _, _ in files]
    info = [facts(p) for p in paths]
    # the merged video faces the way most of its footage does: one mirrored
    # re-upload, even the longest part, does not flip the whole result
    flips = sum(i["dur"] for i, (_, _, m) in zip(info, files) if m)
    turn = flips > sum(i["dur"] for i in info) - flips
    # every frame of every part, not the scan's verdict (it never read most parts):
    # ffmpeg conceals a broken frame and the re-encode is clean, so the merged
    # file's own check cannot see damage carried over from a part. Cached
    why = verify.check([{"path": p} for p in paths], fpcache.CACHE, len(paths), progress, deep=True)
    damaged = [why.get(p) or d for p, d in zip(paths, [g["keep_damage"]] + [r["damage"] for r in g["remove"]])]
    # bits per pixel per second: a bigger picture needs more of them for the same detail
    sizes = [g.get("keep_size") or 0] + [r.get("size") or 0 for r in g["remove"]]
    rates = tiers([n * 8 / max(i["dur"], 0.1) / max(i["w"] * i["h"], 1) for n, i in zip(sizes, info)])
    rank = [quality(i, bool(d), t) for i, d, t in zip(info, damaged, rates)]
    return paths, info, [m != turn for _, _, m in files], [(pl[0], m) for _, pl, m in files], damaged, rank


def preview_group(g, pg, folder=None):
    """What merging would make, from the scan's places (no join is lined up, so each
    cut may still move by a few frames): output facts and the stretch of every part
    used, in seconds of the merged video."""
    writable(folder)
    paths, info, mirrored, places, damaged, rank = _parts(g, pg)
    segs, pos = segments(places, [i["dur"] for i in info], lambda i, j, cut, rough: rough, rank)
    _refuse_damaged(paths, damaged, segs)
    w, h, fps, sound = output(info, segs)
    f = form(info, segs)
    _convert(info, segs, f)
    used, t = [], 0.0
    for i, a, b in segs:
        used.append({"part": i, "from": round(t, 2), "to": round(t + b - a, 2)})
        t += b - a
    return {"out": target(paths[0], folder), "w": w, "h": h, "fps": round(fps, 3), "sound": sound,
            "hdr": f["hdr"] and HDR[f["hdr"][0]], "deep": f["deep"], "layout": f["layout"][0] if sound else None,
            "length": round(t, 2), "used": used,
            "parts": [{"path": g["keep"] if k == 0 else g["remove"][k - 1]["path"],
                       "start": round(pos[k], 2), "end": round(pos[k] + info[k]["dur"], 2),
                       "w": info[k]["w"], "h": info[k]["h"], "audio": info[k]["audio"], "hdr": hdr(info[k]),
                       "damage": damaged[k],
                       "flipped": mirrored[k]} for k in range(len(paths))]}


def lost(info, f):
    """What the merged video (form() `f`) does not hold of one part: such a part is
    never ticked for the Trash for the user."""
    kind, out = hdr(info), []
    if kind and not f["hdr"]:
        out.append(f"its HDR ({kind}) became SDR")
    if info["bits"] > 8 and not f["deep"]:
        out.append(f"its {info['bits']}-bit colour became 8-bit")
    room = next(n for n, name, _ in LAYOUTS if name == f["layout"][0])
    if info["channels"] > room:
        out.append(f"its {info['channels']}-channel sound became {f['layout'][0]}")
    return out


def _refuse_damaged(paths, damaged, segs):
    """A damaged part plays only where no sound part has the footage: that stretch
    may hold the damage, so the group is not merged."""
    for i, _, _ in segs:
        if damaged[i]:
            raise MergeFailed(f"{os.path.basename(paths[i])} is damaged ({damaged[i]}) "
                              "and no sound part has all of its footage")


def merge_group(g, pg, phase, folder=None):
    """Merge one overlap group; returns (merged report group, plan group)."""
    writable(folder)
    paths, info, mirrored, places, damaged, rank = _parts(g, pg)
    cache = filecache.FileCache(fpcache.CACHE, "framehashes")
    try:
        segs, pos = segments(places, [i["dur"] for i in info], _aligner(paths, mirrored, cache), rank)
    finally:
        cache.save()
    _refuse_damaged(paths, damaged, segs)
    total = sum(b - a for _, a, b in segs)
    codec = "hevc" if form(info, segs)["deep"] else "h264"
    out = target(paths[0], folder)
    tmp = out + ".part.mp4"
    try:
        _encode(command(paths, info, segs, mirrored, tmp), total, phase, out)
        got = facts(tmp)["dur"]
        if abs(got - total) > LENGTH_SLACK + 1 / max(i["fps"] for i in info):
            raise MergeFailed(f"the merged video is {got:.1f} s long, not {total:.1f} s")
        why, _ = verify.damage(verify.command({"path": tmp, "codec": codec}, deep=True))
        if why:
            raise MergeFailed(f"the merged video is not sound: {why}")
        os.replace(tmp, out)
    except BaseException:
        if os.path.exists(tmp):
            trash([tmp])            # never unlinked, even a half-written file of ours
        raise
    f = form(info, segs)
    return merged_groups(g, pg, out, [(pos[k], pos[k] + info[k]["dur"], mirrored[k], damaged[k], lost(info[k], f))
                                      for k in range(len(paths))], codec)


def merged_groups(g, pg, out, places, codec):
    """The group as it reads after a merge: the merged video to keep, every part
    listed beside it with its place in it and what the merge lost of it (the app
    ticks the parts that lost nothing). places: (start, end, mirrored, damage, lost) per part."""
    f = facts(out)
    size = os.path.getsize(out)
    parts = [{"path": g["keep"], "size": g["keep_size"], "info": g["keep_info"], "damage": g["keep_damage"],
              "place": g["keep_place"]}] + g["remove"]
    rg = {"kind": "similar", "media": "video", "hold": True, "overlap": False, "merged": True,
          "keep": out, "keep_info": describe(dict(f, path=out, size=size, codec=codec)),
          "keep_size": size, "keep_damage": None, "keep_checked": True, "keep_place": None,
          "remove": [{"path": r["path"], "distance": 0.0, "mirrored": m, "cropped": False,
                      "sharper": False, "clip_at": [round(a, 2), round(b, 2)], "sound": None, "damage": bad,
                      "place": None, "size": r["size"], "info": r["info"], "lost": gone}
                     for r, (a, b, m, bad, gone) in zip(parts, places)],
          "reclaimable": sum(r["size"] for r in parts)}
    pgo = {"kind": "similar", "keep": [out] + [r["path"] for r in parts], "remove": [],
           "sig": dict(pg["sig"], **{out: signature(out)})}
    return rg, pgo


def _overlap(report, gi):
    return 0 <= gi < len(report["groups"]) and report["groups"][gi].get("overlap")


def preview_groups(plan_path, wanted, into=None):
    """{"groups": [preview_group() + {group}], "failed": [{group, why}]}, groups
    numbered from 1 as in --groups; nothing is written."""
    plan, report, _ = load_pair(plan_path)
    done, failed = [], []
    for gi in wanted:
        if not _overlap(report, gi):
            failed.append({"group": gi + 1, "why": "not a group of videos sharing footage"})
            continue
        try:
            done.append(dict(preview_group(report["groups"][gi], plan["groups"][gi], (into or {}).get(gi)), group=gi + 1))
        except MergeFailed as e:
            failed.append({"group": gi + 1, "why": str(e), "folder": isinstance(e, FolderRefused)})
    return {"groups": done, "failed": failed}


def merge_groups(plan_path, wanted, into=None):
    """Merge the overlap groups numbered `wanted` of a saved scan, one after
    another, saving the report and plan after each, so a Cancel keeps what
    finished. Returns {"merged": [{group, path}], "failed": [{group, why}]},
    groups numbered from 1 as in --groups."""
    plan, report, report_path = load_pair(plan_path)
    done, failed = [], []
    for k, gi in enumerate(wanted, 1):
        if not _overlap(report, gi):
            failed.append({"group": gi + 1, "why": "not a group of videos sharing footage"})
            continue
        g = report["groups"][gi]
        phase = f"Merging {plural(1 + len(g['remove']), 'video')}" + (f" (group {k} of {len(wanted)})" if len(wanted) > 1 else "")
        try:
            rg, pg = merge_group(g, plan["groups"][gi], phase, (into or {}).get(gi))
        except MergeFailed as e:
            warn(f"group {gi + 1} not merged: {e}")
            failed.append({"group": gi + 1, "why": str(e)})
            continue
        report["groups"][gi], plan["groups"][gi] = rg, pg
        save_pair(plan_path, plan, report_path, report)
        note(f"Merged into {rg['keep']}")
        done.append({"group": gi + 1, "path": rg["keep"]})
    return {"merged": done, "failed": failed}
