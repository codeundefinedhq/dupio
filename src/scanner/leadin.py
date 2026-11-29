"""Where a video's keyframes sit, as ffprobe would say (time minus the file's start):
the first (the lead-in; else one ffprobe) and all of them, from the MP4/MOV header
where it is plain. See docs/scanner.md and docs/performance.md."""
import json
import os
import struct
import subprocess

MP4_FAMILY = {".mp4", ".m4v", ".mov", ".3gp"}
CONTAINERS = {b"moov", b"trak", b"mdia", b"minf", b"stbl", b"edts"}


class Unsure(Exception):
    """The header holds something the fast path does not model: ask ffprobe."""


def _boxes(f, start, end):
    while start + 8 <= end:
        f.seek(start)
        size, typ = struct.unpack(">I4s", f.read(8))
        hdr = 8
        if size == 1:
            size, hdr = struct.unpack(">Q", f.read(8))[0], 16
        elif size == 0:
            size = end - start
        if size < hdr:
            raise Unsure("bad box size")
        yield typ, start + hdr, start + size
        start += size


def _payload(f, a, n):
    f.seek(a)
    b = f.read(n)
    if len(b) < n:
        raise Unsure("short box")
    return b


def _track(f, a, b):
    """(handler, timescale, edit list, sync samples, sample durations, first
    composition offset)"""
    t = {"edits": None, "sync": None, "stts": [], "cts0": 0}

    def walk(s, e):
        for typ, ps, pe in _boxes(f, s, e):
            if typ in CONTAINERS:
                walk(ps, pe)
            elif typ == b"mdhd":
                v = _payload(f, ps, 1)[0]
                t["ts"] = struct.unpack(">I", _payload(f, ps + (20 if v else 12), 4))[0]
            elif typ == b"hdlr" and "kind" not in t:    # a .mov repeats it in minf, as "alis"
                t["kind"] = _payload(f, ps + 8, 4)
            elif typ == b"elst":
                v = _payload(f, ps, 1)[0]
                n = struct.unpack(">I", _payload(f, ps + 4, 4))[0]
                fmt, size = (">Qq", 20) if v else (">Ii", 12)
                t["edits"] = [struct.unpack(fmt, _payload(f, ps + 8 + i * size, size - 4))
                              for i in range(min(n, 8))]
            elif typ == b"stss":
                n = struct.unpack(">I", _payload(f, ps + 4, 4))[0]
                t["sync"] = struct.unpack(f">{n}I", _payload(f, ps + 8, 4 * n))
            elif typ == b"stts":
                n = struct.unpack(">I", _payload(f, ps + 4, 4))[0]
                t["stts"] = struct.iter_unpack(">II", _payload(f, ps + 8, 8 * n))
            elif typ == b"ctts":
                if struct.unpack(">I", _payload(f, ps + 4, 4))[0]:
                    t["cts0"] = struct.unpack(">i", _payload(f, ps + 12, 4))[0]
    walk(a, b)
    if "ts" not in t or not t["ts"] or "kind" not in t:
        raise Unsure("track without timescale or handler")
    return t


def mp4_offset(path):
    """Lead-in in seconds from an MP4/MOV header."""
    return _mp4(path)[0]


def mp4_keyframes(path):
    """Every keyframe's time in seconds from the file's start, from an MP4/MOV
    header, give or take a frame (decode order); None if it can't be read or every
    frame is a keyframe."""
    if os.path.splitext(path)[1].lower() not in MP4_FAMILY:
        return None
    try:
        return _mp4(path)[1]
    except (Unsure, OSError, struct.error):
        return None


def _keyframe_times(t, first):
    if t["sync"] is None:
        return None             # no stss: every frame is a keyframe
    want, out, n, dts = iter(t["sync"]), [], 1, 0
    k = next(want, None)
    for count, delta in t["stts"]:
        while k is not None and k < n + count:
            out.append(first + (dts + (k - n) * delta) / t["ts"])
            k = next(want, None)
        n += count
        dts += count * delta
    return out


def _mp4(path):
    """(lead-in, keyframe times) from an MP4/MOV header. Raises Unsure for anything the
    fast path does not model: fragments, several picture tracks, a first sample
    that is not a keyframe, several non-empty edits, or no edit list with a
    composition offset (ffmpeg's own shifts apply there)."""
    with open(path, "rb") as f:
        end = os.fstat(f.fileno()).st_size
        moov = mvhd = None
        for typ, ps, pe in _boxes(f, 0, end):
            if typ == b"moof":
                raise Unsure("fragmented")
            if typ == b"moov":
                moov = (ps, pe)
        if not moov:
            raise Unsure("no moov")
        tracks = []
        for typ, ps, pe in _boxes(f, *moov):
            if typ == b"mvhd":
                v = _payload(f, ps, 1)[0]
                mvhd = struct.unpack(">I", _payload(f, ps + (20 if v else 12), 4))[0]
            elif typ == b"trak":
                tracks.append(_track(f, ps, pe))
            elif typ == b"mvex":
                raise Unsure("fragmented")
    if not mvhd:
        raise Unsure("no movie timescale")
    starts, key, keys = [], None, None
    for t in tracks:
        empty, media = 0.0, None
        for dur, mtime in (t["edits"] or []):
            if mtime == -1 and media is None:
                empty += dur / mvhd
            elif media is None:
                media = mtime
            else:
                raise Unsure("several edits")
        if media is None:
            if t["cts0"] and t["kind"] == b"vide":
                raise Unsure("composition offset without an edit list")
            media = 0
        first = empty + max(0, t["cts0"] - media) / t["ts"]
        starts.append(first)
        if t["kind"] == b"vide":
            if key is not None:
                raise Unsure("several picture tracks")
            if t["sync"] is not None and t["sync"][:1] != (1,):
                raise Unsure("first sample is not a keyframe")
            key, keys = first, _keyframe_times(t, first)
    if key is None or not starts:
        raise Unsure("no picture track")
    lead = min(starts)
    return key - lead, keys and [k - lead for k in keys]


def probe_offset(path):
    """Lead-in from one ffprobe call (start time and the first keyframe of the
    first 15 s); 0, as in media.lead_in(), when there is none or it has no time."""
    try:
        r = subprocess.run(["ffprobe", "-v", "quiet", "-select_streams", "v:0",
                            "-read_intervals", "%+15", "-show_entries",
                            "format=start_time:packet=pts_time,flags", "-of", "json", path],
                           capture_output=True, stdin=subprocess.DEVNULL, timeout=60)
        doc = json.loads(r.stdout or b"{}")
        start = float((doc.get("format") or {}).get("start_time") or 0)
        for p in doc.get("packets") or []:
            if "K" in p.get("flags", ""):
                return float(p["pts_time"]) - start
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
        pass
    return 0.0


def offset(path):
    """Lead-in in seconds: from the header for the MP4 family, else ffprobe."""
    if os.path.splitext(path)[1].lower() in MP4_FAMILY:
        try:
            return mp4_offset(path)
        except (Unsure, OSError, struct.error):
            pass
    return probe_offset(path)
