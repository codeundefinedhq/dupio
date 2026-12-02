"""Damage check for the copy a similar group would keep: one ffmpeg read that
stops at the first sign of broken data. Fail safe: a file is sound only when the
read finished clean. How and why: docs/scanner.md, "Damaged files"."""
import os
import re
import subprocess
import threading

import filecache

# Damage in these shows while their packets are parsed, so decoding only the
# keyframes finds it at ~10x the speed: only where each NAL unit carries its
# length (MP4-family and Matroska). In .ts, .mpg or .avi they use start codes and,
# like mpeg4, msmpeg4, mpeg2 and wmv, need every frame decoded.
PARSED = {"h264", "hevc"}
LENGTH_PREFIXED = {".mp4", ".m4v", ".mov", ".3gp", ".3g2", ".mkv", ".webm", ".flv", ".f4v"}
KEYS_ONLY = ["-skip_frame", "nokey", "-skip_loop_filter", "all", "-flags2", "fast"]
# 1/8 size, no IDCT: the bitstream is still read in full, where the errors are
SMALL = ["-skip_loop_filter", "all", "-flags2", "fast", "-skip_idct", "all", "-lowres", "3"]
# a cut AVI or MP4 says so only at warning level; every error-level line counts
BROKEN = re.compile(r"corrupt|truncat|partial file|EOI missing|ended prematurely", re.I)
# with frame threads, h264 reports a broken frame only as this info-level line
CONCEAL = re.compile(r"concealing \d+ DC", re.I)
# what a stream joined mid-way (a TV or IPTV recording, a cut .ts) prints until it
# has a whole GOP; ignored only before the second keyframe, never after it
JOINED = re.compile(r"non-existing PPS|no frame!|decode_slice_header error|SPS unavailable|"
                    r"PPS unavailable|co located POCs unavailable|reference picture missing|"
                    r"Missing reference picture|mmco: unref short failure", re.I)
# a recording stopped mid-frame ends in a broken last GOP; there an error counts
# only once a later keyframe decodes, so damage mid-file is still caught
STREAM = {".ts", ".mts", ".m2ts", ".m2t", ".mpg", ".mpeg", ".vob"}
KEYFRAME = re.compile(r"Parsed_showinfo.*\bn:\s*\d+ ")   # one line per frame; showinfo prints others too
TIMEOUT = 3600

# the rules above, as a cache key: change any of them and every file is checked again
RULES = __import__("hashlib").blake2b(
    repr((sorted(PARSED), sorted(LENGTH_PREFIXED), sorted(STREAM), KEYS_ONLY, SMALL, BROKEN.pattern,
          CONCEAL.pattern, JOINED.pattern, KEYFRAME.pattern, "threads 1", "audio", "stream first GOP", "stream end 2")).encode(),
    digest_size=4).hexdigest()
FIELD = f"damage-{RULES}"
FIELD_DEEP = f"damage-deep-{RULES}"   # --deep-damage-check: every frame decoded
_verdict = {}        # path -> reason or None: every file checked by this process
_lock = threading.Lock()
_cache = None


class Interrupted(Exception):
    """ffmpeg was stopped by a signal (Cancel): its silence proves nothing."""


def command(v, deep=False):
    """The ffmpeg read for one fingerprinted file (`v` has path, and codec or image);
    `deep` decodes every frame of h264/HEVC too, where damage between keyframes hides."""
    if v.get("image"):
        # no -map and no -vf: a HEIC's picture is a grid of streams that refuses -vf
        how, pick, level = SMALL, [], "level+warning"
    else:
        ext = os.path.splitext(v["path"])[1].lower()
        how = KEYS_ONLY if v.get("codec") in PARSED and ext in LENGTH_PREFIXED and not deep else SMALL
        # showinfo logs each decoded keyframe (one info line each): see damage()
        # and the first soundtrack, decoded in full: damage there counts too
        pick, level = ["-map", "0:v:0", "-map", "0:a:0?", "-vf", r"select=eq(pict_type\,PICT_TYPE_I),showinfo"], "level+info"
    # one decoder thread: with more, h264 reports a broken keyframe with no line at
    # all (tested, ffmpeg 8.1). Files are checked side by side instead.
    return (["ffmpeg", "-nostdin", "-loglevel", level, "-threads", "1"]
            + how + ["-i", v["path"]] + pick + (["-an"] if v.get("image") else []) + ["-sn", "-dn", "-f", "null", "-"])


def damage(cmd):
    """(reason, final?): the first line that shows damage, or why the read could
    not prove the file sound; (None, True) only for a clean read to the end.
    A reason that is not final (no ffmpeg, a timeout) is not cached."""
    try:
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.PIPE, text=True, errors="replace")
    except OSError as e:
        return f"not checked: ffmpeg could not run ({e})", False
    timer = threading.Timer(TIMEOUT, p.kill)
    timer.start()
    video = "-vf" in cmd
    stream = video and os.path.splitext(cmd[cmd.index("-i") + 1])[1].lower() in STREAM
    keys, found, pending, since, edge = 0, None, None, 0, None
    assert p.stderr is not None     # stderr=PIPE
    try:
        for line in p.stderr:
            if KEYFRAME.search(line):
                keys += 1
                # the first keyframe after the error can be the broken frame itself;
                # one more means decoding went on past it: mid-file damage
                if pending and keys >= since + 2:
                    found = pending
                    break
                continue
            if line.startswith("[null @"):
                continue    # the output side: HEVC with B-frames trips its dts check, not damage
            hard = "[error]" in line or "[fatal]" in line or bool(CONCEAL.search(line))
            if not (hard or ("[warning]" in line and BROKEN.search(line))):
                continue
            if video and keys < 2 and JOINED.search(line):
                continue
            why = re.sub(r"\[[^\]]*@ 0x[0-9a-f]+\] |\[(error|fatal|warning)\] ", "", line).strip()
            if stream and keys < 2:
                edge = edge or why  # a recording joined mid-stream, or damage: no way to tell
                continue
            if stream and "[fatal]" not in line:
                if not pending:
                    pending, since = why, keys
                continue
            found = why
            break
    finally:
        if found:
            p.kill()
        p.stderr.close()
        rc = p.wait()
        timed_out = not timer.is_alive()
        timer.cancel()
    if found:
        return found, True
    if rc < 0:
        if timed_out:
            return f"not checked: the read took over {TIMEOUT // 60} minutes", False
        raise Interrupted()
    if rc:
        return f"ffmpeg stopped with code {rc}", True
    if video and not keys:
        return "no picture could be decoded", True
    # a recording joined or stopped mid-stream breaks there too, but so does damage
    # there: either way the file is not proven sound, and a proven copy is kept first
    if edge or pending:
        return f"not proven sound, broken in its first or last seconds: {edge or pending}", True
    return None, True


def _cached(verdicts, ap, st, deep):
    """The cached verdict that answers for this mode, or MISSING. A full decode's
    verdict answers a keyframe check too; a keyframe check's only when it found damage."""
    hit = verdicts.get(ap, FIELD_DEEP, st)
    if hit is filecache.MISSING:
        hit = verdicts.get(ap, FIELD, st)
        if deep and hit is None:
            return filecache.MISSING
    return hit


def check(vs, cache, jobs, progress=None, deep=False):
    """{path: reason} for every file of `vs` not proven sound, reading only the
    files with no cached verdict for their current state. Biggest first, so one
    long video does not finish alone at the end."""
    global _cache
    from concurrent.futures import ThreadPoolExecutor
    if _cache is None:
        _cache = filecache.FileCache(cache, "verified")
    verdicts = _cache
    todo, states = [], {}
    for v in vs:
        ap = os.path.abspath(v["path"])
        st = states[ap] = filecache.state(ap)
        hit = _cached(verdicts, ap, st, deep)
        if st is None:
            _verdict[ap] = "not checked: the file could not be read"
        elif hit is not filecache.MISSING:
            _verdict[ap] = hit
        else:
            todo.append(v)
    if todo:
        todo.sort(key=lambda v: -states[os.path.abspath(v["path"])][0])
        done = [0]

        def one(v):
            ap = os.path.abspath(v["path"])
            cmd = command(v, deep)
            r, final = damage(cmd)
            with _lock:
                done[0] += 1
                if progress:
                    progress("Checking kept copies for damage", done[0], len(todo), v["path"])
                _verdict[ap] = r
            if final:
                # a read that decodes every frame in both modes answers a deep check too
                verdicts.put(ap, FIELD_DEEP if cmd == command(v, deep=True) else FIELD, r, states[ap])
        try:
            with ThreadPoolExecutor(max_workers=min(jobs, len(todo))) as ex:
                list(ex.map(one, todo))
        finally:
            verdicts.save()       # what finished is kept, even on a Cancel
    return {v["path"]: r for v in vs if (r := _verdict[os.path.abspath(v["path"])])}


def changed_damage(path, image, cache):
    """Why a file whose state (ctime included) has no verdict cached is not sound,
    read now; None when a verdict for its state is cached (the file is as it was
    checked, whatever the verdict: the user may have chosen it) or the read is clean."""
    global _cache
    if _cache is None:
        _cache = filecache.FileCache(cache, "verified")
    ap = os.path.abspath(path)
    st = filecache.state(ap)
    if st is None:
        return "not checked: the file could not be read"
    if _cached(_cache, ap, st, False) is not filecache.MISSING:
        return None
    r, final = damage(command({"path": ap, "image": image}, deep=True))
    if final:
        _cache.put(ap, FIELD_DEEP, r, st)
        _cache.save()
    return r


def known(path):
    """The reason a file this process checked is not proven sound; None if it
    is sound or was never checked (see checked())."""
    return _verdict.get(os.path.abspath(path))


def checked(path):
    """Did this process check the file? A copy never checked is never trusted."""
    return os.path.abspath(path) in _verdict
