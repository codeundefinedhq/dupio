"""Reading one video or image: probe, frames, sound, fingerprint, keyframes."""

import json
import math
import os
import re
import sys

import leadin
import verify
from runtime import INTERRUPTED, Killed, _run, picturehash, popcount, soundclip

# ---------------------------------------------------------------------------
# Similar videos (always on with ffmpeg): the same footage in a different file -- re-encoded,
# resized, re-muxed, mirrored, letterboxed, watermarked or slightly trimmed.
# Byte hashing can't see these, so each video gets a fingerprint instead:
#
#   picture  FRAMES frames sampled evenly through its length, black bars cropped
#            off, each reduced to a 64-bit perceptual hash (DCT, like pHash) plus
#            the hash of its mirror image
#   sound    the loudness envelope around the same sample points
#
# Two videos match when their lengths agree, almost every pair of frames is within
# --video-distance bits (in one orientation), and the soundtracks don't disagree.
#
# Images get the same picture hash from one frame, no bar crop (an image's edges are
# its content), compared within --image-distance and near-equal aspect ratio.
#
# --clips adds a timeline fingerprint to find a clip cut out of a longer video:
# the video's keyframes (the full pictures it stores every few seconds), read
# without rebuilding the frames in between, each with its time.

VIDEO_EXT = {".mp4", ".m4v", ".mov", ".mkv", ".avi", ".wmv", ".asf", ".flv", ".f4v", ".webm",
             ".mpg", ".mpeg", ".3gp", ".3g2", ".ts", ".mts", ".m2ts", ".m2t", ".vob", ".ogv", ".mxf"}
FRAMES = 12            # frames sampled per video
GRID = 64              # each frame is read from ffmpeg as 64x64 greyscale
DARK = 40              # a bar row/column never gets brighter than this
MATCH = 0.8            # share of frame pairs that must be within the distance
STATIC = 8             # mean change between frames below this = near-still video
AUDIO_RATE = 4000      # Hz: plenty for a loudness envelope
AUDIO_WIN = 2.0        # seconds of sound read at each sample point
AUDIO_BLOCKS = 4       # loudness values per window
AUDIO_FLAT = 0.05      # envelope spread below this (log10 units) is a steady hum
AUDIO_MIN_CORR = 0.9   # soundtracks correlating less than this are different
CLIP_TOLERANCE = 5.0   # --clips: seconds a clip's picture may be off in time from the long video's
CLIP_SPACING = 1.0     # --clips: keep at most one keyframe per this many seconds
CLIP_MIN = 6.0         # --clips: shortest clip looked for, in seconds
CLIP_EXACT_MIN = 3     # --clips: frames compared at exact times needed to judge a clip
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tif", ".tiff",
             ".heic", ".heif", ".avif"}
IMAGE_DISTANCE = 6     # an image has one hash, not 12 frames: match it tighter
IMAGE_DISTANCE_MAX = 7   # 8+ costs ~8x in the band index (114 s per 50k images)
                         # and pairs unrelated random hashes
IMAGE_MIN_SIDE = 32    # smaller pictures (icons) carry too little to compare
FULL_STEP = 2.0        # --clips, sparse keyframes: one picture per this many seconds
# cheaper decoding: the frames end up 64x64, so deblocking is wasted work, and one
# thread per decoder beats frame-threading when we only need a frame or two
DECODE = ["-skip_loop_filter", "all", "-flags2", "fast"]

# Rough bits needed for the same picture quality, relative to H.264. Used only to
# compare bitrates across codecs when choosing which copy to keep.
CODEC_COST = {"av1": 0.5, "hevc": 0.6, "vp9": 0.65, "h264": 1.0, "vp8": 1.2,
              "mpeg4": 1.6, "msmpeg4v3": 1.8, "wmv3": 1.6, "mpeg2video": 2.2,
              "mpeg1video": 2.8, "mjpeg": 5.0}


def probe(path):
    """Facts about a file's first real video stream, or None if it has none.
    One ffprobe also reads the first 15 s of packets, for the lead-in."""
    r = _run(["ffprobe", "-v", "error", "-read_intervals", "%+15",
              "-show_entries", "stream=index,codec_type,width,height,duration,codec_name"
              ":stream_disposition=attached_pic:format=duration,start_time"
              ":packet=stream_index,pts_time,flags",
              "-of", "json", path], 60)
    if r is None or r.returncode != 0:
        return None
    try:
        doc = json.loads(r.stdout)
        streams = doc.get("streams") or []
        video = [s for s in streams if s.get("codec_type") == "video"
                 and not s.get("disposition", {}).get("attached_pic")]
        if not video:
            return None             # audio only, or cover art on an audio file
        st = video[0]
        dur = float(doc.get("format", {}).get("duration") or st.get("duration") or 0)
        w, h = int(st["width"]), int(st["height"])
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    if dur <= 0 or w <= 0 or h <= 0:
        return None
    try:
        start = float(doc.get("format", {}).get("start_time") or 0)
    except ValueError:
        start = 0.0
    # v:0, the stream frames_at() decodes: the first video stream, cover art or not
    v0 = next(s.get("index") for s in streams if s.get("codec_type") == "video")
    packets = [pk for pk in doc.get("packets") or [] if pk.get("stream_index") == v0]
    keys, upto = [], 0.0
    for pk in packets:
        try:
            t = float(pk["pts_time"]) - start
        except (KeyError, ValueError):
            continue
        upto = max(upto, t)
        if "K" in pk.get("flags", ""):
            keys.append(t)
    return {"dur": dur, "w": w, "h": h, "codec": st.get("codec_name") or "?",
            "off": lead_in(packets, start, dur), "keys": keys, "upto": upto,
            "audio": any(s.get("codec_type") == "audio" for s in streams)}


def display_size(path):
    """(width, height) of the first video stream as it plays, rotation applied
    (a phone stores a vertical video wide), or None if ffprobe can't say."""
    r = _run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
              "stream=width,height:stream_side_data=rotation:stream_tags=rotate",
              "-of", "json", path], 30)
    if r is None or r.returncode != 0:
        return None
    try:
        st = (json.loads(r.stdout).get("streams") or [{}])[0]
        w, h = int(st["width"]), int(st["height"])
        rot = next((s["rotation"] for s in st.get("side_data_list") or [] if "rotation" in s),
                   (st.get("tags") or {}).get("rotate", 0))
        turned = round(float(rot)) % 180 == 90
    except (ValueError, KeyError, TypeError, AttributeError, IndexError):
        return None
    return (h, w) if turned else (w, h)


LEAD_MIN = 0.05        # seconds of lead-in below which a video starts on its first frame
STREAM_PREROLL = 10.0  # seconds a .ts seek starts early: past a broadcast GOP (0.5-5 s)


def lead_in(packets, start, dur):
    """Seconds from the file's start to its first keyframe: what a recording
    joined mid-stream (a .ts capture) carries before it can show a picture.
    Copies of it drop or keep that lead-in alike, so frames are sampled after it."""
    for pk in packets:
        if "K" in pk.get("flags", ""):
            try:
                off = float(pk["pts_time"]) - start
            except (KeyError, ValueError):
                return 0.0
            return off if LEAD_MIN <= off < dur / 2 else 0.0
    return 0.0


def bars(frames):
    """(top, bottom, left, right) black-bar size in GRID pixels: the smallest bar
    any frame with picture shows, so one dark scene can't eat real content."""
    G, found = GRID, None
    for px in frames:
        if px is None or max(px) - min(px) < picturehash.FLAT:
            continue
        rows = [max(px[y * G:(y + 1) * G]) < DARK for y in range(G)]
        cols = [max(px[x::G]) < DARK for x in range(G)]

        def run(flags):
            n = 0
            for f in flags:
                if not f:
                    break
                n += 1
            return n
        cur = (run(rows), run(rows[::-1]), run(cols), run(cols[::-1]))
        found = cur if found is None else tuple(map(min, found, cur))
    cap = int(G * 0.3)              # never crop more than 30% from a side
    return tuple(min(v, cap) for v in found) if found else (0, 0, 0, 0)


def seek_groups(times, keys, upto, stream):
    """`times` split into runs read from one seek each: a time joins the run
    before it when no keyframe in `keys` (known up to `upto` s) lies between
    them, or in a stream format when it is less than STREAM_PREROLL later."""
    runs = []
    for t in times:
        if runs and ((stream and t - runs[-1][-1] < STREAM_PREROLL) or (
                t <= upto and not any(runs[-1][-1] < k <= t for k in keys))):
            runs[-1].append(t)
        else:
            runs.append([t])
    return runs


def frames_at(path, runs, audio):
    """Raw GRIDxGRID frames at the times in `runs` (seek_groups()) and the sound
    after each, from ONE ffmpeg run: one seek per run, decoding on to the rest of
    it. If a frame comes back missing it tries a seek per time, then no sound,
    then one ffmpeg per frame, so each frame stays tied to its own time."""
    import tempfile
    times = [t for run in runs for t in run]
    n, G = len(times), GRID
    # a seek in a .ts can land past the time asked for, and the picture then waits
    # for the next keyframe: seek early, then cut to the exact time by timestamp
    pre = STREAM_PREROLL if os.path.splitext(path)[1].lower() in verify.STREAM else 0.0
    seek = [max(0.0, run[0] - pre) for run in runs]
    cmd = ["ffmpeg", "-v", "error", "-nostdin"]
    for s in seek:
        cmd += DECODE + ["-threads", "1", "-ss", f"{s:.3f}", "-i", path]

    def ms(x):
        return float(f"{x:.3f}")

    def target(t):              # where a seek of its own would cut: -ss and trim in ms
        own = max(0.0, t - pre)
        return ms(own) + (ms(t - own) if pre else 0.0)
    fc, i = [], 0
    for r, (run, s) in enumerate(zip(runs, seek)):
        rel = [ms(run[0] - s)] + [target(t) - ms(s) for t in run[1:]]   # after the seek point
        head = f"trim=start={rel[0]:.3f},setpts=PTS-STARTPTS," if pre else ""
        if len(run) > 1:
            # trim's end stops the decoder (behind select alone it runs to the end of
            # the file); 0.1 ms under each time, so a frame on it counts, as trim's >=
            pick = "+".join(f"gte(t,{d - 1e-4:.4f})*lt(prev_t,{d - 1e-4:.4f})" for d in rel[1:])
            head = (f"trim={f'start={rel[0]:.3f}:' if pre else ''}end={rel[-1] + 1:.3f},"
                    f"select='isnan(prev_t)+{pick}',")
        fc.append(f"[{r}:v:0]{head}trim=end_frame={len(run)},"
                  f"scale={G}:{G}:flags=area,format=gray,setsar=1[v{r}]")
        if audio:
            src = [f"[{r}:a:0]"] if len(run) == 1 else [f"[s{r}_{k}]" for k in range(len(run))]
            if len(run) > 1:
                fc.append(f"[{r}:a:0]asplit={len(run)}" + "".join(src))
            for k, d in enumerate(rel):
                start = f"start={d:.3f}:" if pre or k else ""
                fc.append(f"{src[k]}atrim={start}duration={AUDIO_WIN},"
                          f"asetpts=PTS-STARTPTS,aresample={AUDIO_RATE},"
                          f"aformat=sample_fmts=s16:channel_layouts=mono,"
                          f"apad=whole_dur={AUDIO_WIN}[a{i}]")
                i += 1
    fc.append("".join(f"[v{r}]" for r in range(len(runs))) + f"concat=n={len(runs)}:v=1:a=0[vout]")
    tmp = None
    if audio:
        fc.append("".join(f"[a{k}]" for k in range(n)) + f"concat=n={n}:v=0:a=1[aout]")
        fd, tmp = tempfile.mkstemp(prefix="dedupe-", suffix=".pcm")
        os.close(fd)
    cmd += ["-filter_complex", ";".join(fc), "-map", "[vout]",
            "-fps_mode", "passthrough", "-f", "rawvideo", "pipe:1"]
    if tmp:
        cmd += ["-map", "[aout]", "-f", "s16le", "-y", tmp]
    try:
        r = _run(cmd, 300)
        sound = None
        if tmp and r is not None and r.returncode == 0:
            with open(tmp, "rb") as f:
                sound = f.read()
    finally:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    if r is not None and r.returncode == 0 and len(r.stdout) == n * G * G:
        return [r.stdout[i * G * G:(i + 1) * G * G] for i in range(n)], sound
    if len(runs) < n:           # two times on one frame (under 1 fps), or no frame within 1 s
        return frames_at(path, [[t] for t in times], audio)
    if audio:
        return frames_at(path, runs, False)    # maybe the sound was the problem
    out = []
    for t in times:
        s = max(0.0, t - pre)
        c = f"trim=start={t - s:.3f},setpts=PTS-STARTPTS," if pre else ""
        r = _run(["ffmpeg", "-v", "error", "-nostdin"] + DECODE +
                 ["-ss", f"{s:.3f}", "-i", path, "-an", "-sn", "-dn",
                  "-frames:v", "1", "-vf", f"{c}scale={G}:{G}:flags=area,format=gray",
                  "-f", "rawvideo", "pipe:1"], 120)
        out.append(r.stdout if r is not None and r.returncode == 0 and len(r.stdout) == G * G else None)
    return out, None


def loudness(raw, times, dur):
    """log10 RMS of each AUDIO_BLOCKS block per window, None for blocks that
    aren't real sound (past the end of the file, or padding); None overall if
    the envelope says nothing (silence, a steady hum)."""
    import array
    a = array.array("h")
    a.frombytes(raw[:len(raw) // 2 * 2])
    if sys.byteorder == "big":
        a.byteswap()
    step = AUDIO_WIN / AUDIO_BLOCKS
    blk = int(AUDIO_RATE * step)
    if len(a) < len(times) * AUDIO_BLOCKS * blk:
        return None
    env = []
    for w, t in enumerate(times):
        for k in range(AUDIO_BLOCKS):
            i = w * AUDIO_BLOCKS + k
            if t + (k + 1) * step > dur:
                env.append(None)        # the window ran off the end: padding
                continue
            seg = a[i * blk:(i + 1) * blk]
            rms = math.sqrt(sum(s * s for s in seg) / blk)
            # exact digital silence is what padding looks like, so it's no evidence
            env.append(math.log10(rms + 1) if rms > 0 else None)
    real = [e for e in env if e is not None]
    if len(real) < len(env) // 2:
        return None
    mean = sum(real) / len(real)
    spread = math.sqrt(sum((e - mean) ** 2 for e in real) / len(real))
    return env if spread >= AUDIO_FLAT else None


def stillness(hashes):
    """Mean bit change between consecutive frames with picture."""
    hs = [h[0] for h in hashes if h is not None]
    if len(hs) < 2:
        return 0.0
    return sum(popcount(x ^ y) for x, y in zip(hs, hs[1:])) / (len(hs) - 1)


def fingerprint(path):
    """Sampled-frame fingerprint of a video, or None if it can't be read."""
    info = probe(path)
    if info is None:
        return None
    off = info["off"]
    times = [off + (info["dur"] - off) * (i + 0.5) / FRAMES for i in range(FRAMES)]
    # every keyframe from the MP4 header, else those in ffprobe's first 15 s
    keys = leadin.mp4_keyframes(path)
    stream = os.path.splitext(path)[1].lower() in verify.STREAM
    runs = seek_groups(times, *((keys, info["dur"]) if keys is not None
                                else (info["keys"], info["upto"])), stream)
    raw, sound = frames_at(path, runs, info["audio"])
    crop = bars(raw)
    hashes = picturehash.hashes(raw, crop)
    return {"dur": info["dur"], "w": info["w"], "h": info["h"],
            "codec": info["codec"], "frames": hashes, "bars": crop, "off": off,
            "static": stillness(hashes) < STATIC,
            "audio": loudness(sound, times, info["dur"]) if sound else None}


def image_fingerprint(path):
    """{w, h, hash} of a still image, hash None if it is too small or blank; None
    if ffmpeg can't read it. EXIF rotation is applied by ffmpeg before hashing."""
    # output-side -s, not -vf: ffmpeg 8 builds HEIC tile grids in its own complex
    # filtergraph, and -vf on that stream is refused
    r = _run(["ffmpeg", "-v", "info", "-nostdin", "-i", path, "-frames:v", "1",
              "-s", f"{GRID}x{GRID}", "-sws_flags", "area", "-pix_fmt", "gray",
              "-f", "rawvideo", "pipe:1"], 60)
    if r is None or r.returncode != 0 or len(r.stdout) < GRID * GRID:
        return None
    err = r.stderr.decode(errors="ignore")
    # a HEIC's stream #0 is one 512x512 tile; the grid line has the real size
    m = (re.search(r"Tile Grid:.*?, (\d+)x(\d+)", err)
         or re.search(r"Video:.*?, (\d+)x(\d+)", err))
    if not m:
        return None
    w, h = int(m.group(1)), int(m.group(2))
    small = min(w, h) < IMAGE_MIN_SIDE
    return {"image": True, "w": w, "h": h,
            "hash": None if small else picturehash.hashes([r.stdout[:GRID * GRID]], (0, 0, 0, 0))[0]}


def timed_frames(path, threads, keyonly, span=None):
    """[(time, GRIDxGRID frame)] from one ffmpeg pass: only the keyframes, or
    (keyonly=False) one frame per FULL_STEP seconds out of every frame, or every
    frame of `span` (start, seconds), timed from the start of the file."""
    G = GRID
    pre = ["-skip_frame", "nokey"] if keyonly else []
    if span:
        pre += ["-ss", f"{span[0]:.3f}", "-t", f"{span[1]:.3f}"]
    # not fps=: each of its ticks takes the last frame before the next, labelled
    # ~1 s early at 1/2 fps; select keeps every picked frame's own time
    vf = "" if keyonly or span else f"select='isnan(prev_selected_t)+gte(t-prev_selected_t\\,{FULL_STEP:g})',"
    r = _run(["ffmpeg", "-v", "info", "-nostdin"] + pre + DECODE +
             ["-threads", str(threads), "-i", path, "-an", "-sn", "-dn",
              "-vf", f"{vf}showinfo,scale={G}:{G}:flags=area,format=gray",
              "-fps_mode", "passthrough", "-f", "rawvideo", "pipe:1"], 6 * 3600)
    if r is None or r.returncode != 0 or len(r.stdout) < G * G:
        return []
    times = [float(m) + (span[0] if span else 0.0) for m in re.findall(
        rb"Parsed_showinfo.*?pts_time:\s*(-?[\d.]+)", r.stderr)]
    raw = [r.stdout[i:i + G * G] for i in range(0, len(r.stdout) - G * G + 1, G * G)]
    return list(zip(times, raw))


def kf_max_gap(tol):
    """Mean keyframe gap above which a video is read in full: a gap wider than
    the 2*tol verify window leaves it empty. Never below 2*FULL_STEP, where
    reading in full would be no denser than the keyframes."""
    return max(2 * tol, 2 * FULL_STEP)


def _too_sparse(n, dur, gap):
    """Are n keyframes too few for a dur-second video, so it is read in full?"""
    return (dur > 2 * gap and n < dur / gap) or (dur >= CLIP_MIN and n < CLIP_EXACT_MIN)


def keyframes(path, threads, gap, dur):
    """([[time, hash], ...], read in full?) for --clips, `dur` the fingerprint's length.
    A hash is [picture, mirror image, then the picture zoomed in by each of
    picturehash.ZOOMS]. Only keyframes are
    decoded (-skip_frame nokey), so nothing between them is rebuilt. All-intra
    videos are thinned to one per CLIP_SPACING seconds. A video whose keyframes
    are further apart than `gap` on average is read in full instead (slow, but
    only for that file), and so is a clip too short for that rule with too few
    keyframes to be judged."""
    frames = timed_frames(path, threads, True)
    full = False
    if _too_sparse(len(frames), dur, gap):
        dense = timed_frames(path, threads, False)
        full = True             # tried: a failed read is not tried again every scan
        if dense:
            frames = dense
    pairs, last = [], None
    for t, px in frames:
        if last is None or t >= last + CLIP_SPACING:
            pairs.append((t, px))
            last = t
    if not pairs:
        return None, full
    crop = bars([px for _, px in pairs][::max(1, len(pairs) // 40)])
    px = [px for _, px in pairs]
    zooms = [[z and z[0] for z in picturehash.hashes(px, picturehash.inset(crop, m, GRID))]
             for m in picturehash.ZOOMS]
    out = [[round(t, 2), h + [z[i] for z in zooms]]
           for i, ((t, _), h) in enumerate(zip(pairs, picturehash.hashes(px, crop))) if h is not None]
    return out or None, full


def timeline_for(entry, gap):
    """The cached keyframe timeline, False if it must be read, None if reading
    failed before (reading again won't help). A keyframes-only timeline accepted
    at a wider gap than `gap` may be too sparse now, so it is read again, and so
    is one whose hashes lack the zoomed-in ones (cropped clips go unfound without)."""
    if not entry or "kf" not in entry:
        return False
    kf = entry["kf"]
    if kf and len(kf[0][1]) < 2 + len(picturehash.ZOOMS):
        return False
    if entry.get("kf_full") and not entry.get("kf_pts"):
        return False            # read in full through fps=, its times ~1 s early
    if not entry.get("kf_full") and (entry.get("kf_gap", math.inf) > gap or (
            kf is not None and _too_sparse(len(kf), entry["fp"]["dur"], gap))):
        return False
    return kf


def _fingerprint_job(task):
    """Runs in a worker process, so hashing (pure Python) uses every core."""
    path, need_fp, need_dense, need_snd, threads, gap, dur = task
    is_image = os.path.splitext(path)[1].lower() in IMAGE_EXT
    try:
        fp = (image_fingerprint(path) if is_image else fingerprint(path)) \
            if need_fp else None
        if need_fp and need_dense:
            dur = fp["dur"] if fp else 0
        dense = keyframes(path, threads, gap, dur) if need_dense else None
        snd = soundclip.timeline(path) if need_snd else None
    except Killed:
        return INTERRUPTED
    return fp, dense, snd


def signature(path):
    """What 'the same file' means for a plan: size, mtime and inode unchanged."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return [st.st_size, st.st_mtime_ns, st.st_ino]
