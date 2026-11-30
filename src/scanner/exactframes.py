"""Frames of a video at exact times, for the clip step's exact-time check: the
frame one before each time, at it and one after, decoded from as few seeks as
give the same frames as one seek per time (docs/scanner.md, "Exact-time check")."""
import os

import leadin
import verify
from media import DECODE, GRID, STREAM_PREROLL
from runtime import _run

SLACK = (-0.05, 0.0, 0.05)   # one frame either side of each exact time
KEY_MARGIN = 0.1     # keyframe times from the header are decode-order times, a frame off
RUNS_PER_FFMPEG = 4   # seeks per ffmpeg run: 24 left cores idle at a round's end behind
                      # 60 s runs (repo folder --clips: 307 s against 236 s at 4)


def frames_near(path, times, threads=1):
    """For each time, the frame one before it, at it and one after (GRIDxGRID),
    from ONE ffmpeg run with one seek per time; None where a frame is missing.
    The reference frames_by_runs() must match."""
    G, n = GRID, len(SLACK)
    pre = STREAM_PREROLL if _stream(path) else 0.0
    cmd, fc = ["ffmpeg", "-v", "error", "-nostdin"], []
    for i, t in enumerate(times):
        start = max(0.0, t + SLACK[0])
        seek = max(0.0, start - pre)
        cmd += DECODE + ["-threads", str(threads), "-ss", f"{seek:.3f}", "-i", path]
        cut = f"trim=start={start - seek:.3f},setpts=PTS-STARTPTS," if pre else ""
        fc.append(f"[{i}:v:0]{cut}trim=end_frame={n},scale={G}:{G}:flags=area,format=gray,setsar=1,"
                  f"tpad=stop={n}:stop_mode=clone,trim=end_frame={n}[v{i}]")
    fc.append("".join(f"[v{i}]" for i in range(len(times))) + f"concat=n={len(times)}:v=1:a=0[o]")
    r = _run(cmd + ["-filter_complex", ";".join(fc), "-map", "[o]", "-fps_mode", "passthrough",
                    "-f", "rawvideo", "pipe:1"], 300)
    if r is None or r.returncode != 0 or len(r.stdout) != len(times) * n * G * G:
        return [[None] * n for _ in times]
    return [[r.stdout[(i * n + k) * G * G:(i * n + k + 1) * G * G] for k in range(n)]
            for i in range(len(times))]


def _stream(path):
    return os.path.splitext(path)[1].lower() in verify.STREAM


def seek_runs(path, times):
    """`times` sorted and split into runs decoded from one seek each: a time joins
    the run before it when both seeks start decoding at the same keyframe, which
    the MP4 header says (with KEY_MARGIN to spare). Other formats: one seek per time."""
    # not stream formats: a broken .ts recording (scratch/fmt/rec.ts) gave other
    # frames decoded on than seeked to, every time; intact ones matched
    keys = None if _stream(path) else leadin.mp4_keyframes(path)
    runs: list[list[float]] = []
    for t in sorted(set(times)):
        s = max(0.0, t + SLACK[0])
        if runs:
            p = max(0.0, runs[-1][-1] + SLACK[0])
            if keys is not None and not any(p - KEY_MARGIN < k <= s + KEY_MARGIN for k in keys):
                runs[-1].append(t)
                continue
        runs.append([t])
    return runs


def frames_by_runs(path, runs, threads=1):
    """{time: frames_near()'s three frames} for every time in `runs` (seek_runs()),
    one seek per run, decoding on through the rest of it. The times of a failed
    ffmpeg run are decoded one by one by frames_near()."""
    out = {}
    for c in range(0, len(runs), RUNS_PER_FFMPEG):
        part = runs[c:c + RUNS_PER_FFMPEG]
        got = _decode_runs(path, part, threads)
        for run, trios in zip(part, got):
            out.update(zip(run, trios))
    for t in [t for t, trio in out.items() if trio is None]:
        out[t] = frames_near(path, [t], threads)[0]     # one ffmpeg each: one bad seek fails no other
    return out


def _decode_runs(path, runs, threads):
    """Per run, per time, its three frames, or None for every time of a run when
    the ffmpeg run fails or comes back short."""
    G, n = GRID, len(SLACK)
    pre = STREAM_PREROLL if _stream(path) else 0.0
    cmd, fc, outs = ["ffmpeg", "-v", "error", "-nostdin"], [], []

    def ms(x):
        return float(f"{x:.3f}")
    for r, run in enumerate(runs):
        starts = [max(0.0, t + SLACK[0]) for t in run]
        seek = max(0.0, starts[0] - pre)
        cmd += DECODE + ["-threads", str(threads), "-ss", f"{ms(seek):.3f}", "-i", path]
        # where a seek of its own would cut, after this run's seek: -ss and the
        # stream trim are both in whole ms; 0.1 ms under, so a frame on it counts
        rel = []
        for s in starts:
            own = max(0.0, s - pre)
            rel.append(ms(own) + (ms(s - own) if pre else 0.0) - ms(seek))
        # no end trim: ffmpeg stops once every branch has its frames (tested), and a
        # trim could cut a slow video (under 3 fps) short and clone where a seek would not
        base = f"[{r}:v:0]scale={G}:{G}:flags=area,format=gray,setsar=1"
        if len(run) == 1:
            head = f"trim=start={rel[0]:.3f},setpts=PTS-STARTPTS," if pre else ""
            fc.append(f"[{r}:v:0]{head}trim=end_frame={n},scale={G}:{G}:flags=area,format=gray,setsar=1,"
                      f"tpad=stop={n}:stop_mode=clone,trim=end_frame={n}[o{r}_0]")
        else:
            fc.append(base + f",split={len(run)}" + "".join(f"[s{r}_{k}]" for k in range(len(run))))
            for k, d in enumerate(rel):
                at = max(0.0, d - 1e-4)
                fc.append(f"[s{r}_{k}]trim=start={at:.4f},trim=end_frame={n},"
                          f"tpad=stop={n}:stop_mode=clone,trim=end_frame={n}[o{r}_{k}]")
        outs += [f"[o{r}_{k}]" for k in range(len(run))]
    fc.append("".join(outs) + f"concat=n={len(outs)}:v=1:a=0[o]")
    res = _run(cmd + ["-filter_complex", ";".join(fc), "-map", "[o]", "-fps_mode", "passthrough",
                      "-f", "rawvideo", "pipe:1"], 600)
    if res is None or res.returncode != 0 or len(res.stdout) != len(outs) * n * G * G:
        return [[None] * len(run) for run in runs]
    raw, i, got = res.stdout, 0, []
    for run in runs:
        got.append([[raw[(i + j) * n * G * G + k * G * G:(i + j) * n * G * G + (k + 1) * G * G]
                     for k in range(n)] for j in range(len(run))])
        i += len(run)
    return got
