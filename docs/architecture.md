# Architecture

> Files, data flow, and the report and plan formats

## Files

```
dedupe.py         # scanner + Trash step; CLI, also run by the app
edit_plan.py      # writes the app's ticks into dedupe-plan.json before --delete
clipvote.py       # clip voting with numpy, from a flat keyframe index
vidmatch.py       # video matching's frame test with numpy, a window at a time
imgmatch.py       # image matching's candidate pairs with numpy, all at once
main.js           # Electron main process
preload.js        # window.api bridge (contextBridge)
index.html        # the whole UI: markup, <style>, <script>
make-samples.sh   # builds samples/ with ffmpeg
tools/bench.py    # short old-vs-new speed test on a cache slice (docs/performance.md)
samples/          # test duplicates (git-ignored)
screenshots/      # reference screenshots of the UI
dist/             # npm run build output (git-ignored)
```

## Data Flow

```
index.html ──api.scan──▶ main.js ──spawn──▶ python3 dedupe.py ROOT --flags
                                              │ stderr: log + "@progress" lines
                                              │ stdout: report JSON
                                              ▼
                      ROOT/dedupe-report.json   (what the app shows)
                      ROOT/dedupe-plan.json     (what --delete acts on)

index.html ──api.saveTicks──▶ main.js: ticks saved into dedupe-report.json
index.html ──api.del(choice)──▶ main.js ──▶ edit_plan.py (ticks → plan)
                                          ──▶ dedupe.py --delete PLAN (re-verify, Trash)
```

- **Progress**: with `DEDUPE_PROGRESS=1`, `dedupe.py` prints `@progress<TAB>phase<TAB>n<TAB>total<TAB>path` on stderr. `main.js` batches log and progress lines and sends the newest once per frame.
- **Saved results**: choosing a folder that has both JSON files offers *Load saved results* (groups, ticks, settings), *Start fresh* (default settings, no scan) or *Cancel*.
- **Older saved results**: a report that lacks something the current scanner writes is offered as *Update and load* instead. `main.js` runs each entry of `MIGRATIONS` whose `needs(report)` is true, writes the updated report over the old one, then shows it; ticks and settings carry over. There are no version numbers: when the report gains a field, add a migration that detects its absence and fills it in, in the same change.
- **Gentle mode** (Options → "High performance" off): fewer jobs and I/O threads, lower process priority.

## window.api (preload.js)

| Call | Does |
| --- | --- |
| `pick()` | folder picker; resolves to a path or nothing |
| `saved(root)` | `{none}`, `{fresh}`, `{report, missing}`, `{error}`, or `{}` when cancelled |
| `scan(root, flags, settings)` | runs the scanner; resolves to the report |
| `cancel()` | stops a running scan: SIGINT to its whole process group (workers and `ffmpeg` too), SIGKILL after 15 s; repeat calls do nothing |
| `saveTicks(ticks)` | stores `{path: ticked}` in the report |
| `del(choice)` | `{groupIndex: {keep, remove}}` → plan → Trash |
| `thumb(path)` | Quick Look thumbnail PNG path, cached; newest request first |
| `open(path)`, `reveal(path)`, `copy(text)` | default app, Finder, clipboard |

## Report Format (dedupe-report.json)

```jsonc
{
  "root": "/abs/folder",
  "files_scanned": 1234,
  "reclaimable_bytes": 123456,          // the suggested removals only
  "groups": [
    { "kind": "exact", "size": 1048576, "count": 3, "reclaimable": 2097152,
      "keep": ["/abs/a.jpg"], "remove": ["/abs/a (1).jpg", "/abs/b/a.jpg"] },
    { "kind": "similar", "media": "video",  // or "image"
      "hold": false,                        // true: sharper clip, everything stays
      "keep": "/abs/x.mp4", "keep_info": "640x360  h264  0:40  6.9 MiB  1.4 Mb/s",
      "keep_size": 7182336,
      "remove": [{ "path": "/abs/y.mp4", "distance": 2.3, "mirrored": false,
                   "sharper": false, "clip_at": [5.0, 20.0], "sound": 0.97,
                   "size": 5169152, "info": "960x540  h264  0:15  4.9 MiB  2.8 Mb/s" }],
      "reclaimable": 5169152 }
  ],
  "ui": { /* the app's settings for this scan */ },
  "ticks": { "/abs/y.mp4": true }       // added by the app
}
```

- `info` / `keep_info` fields are separated by two spaces: video `resolution codec length size bitrate`, image `resolution format size`. The app splits on that.
- A `hold` group lists sharper clips: nothing in it is suggested for removal.

## Plan Format (dedupe-plan.json)

Same groups, same order. `exact` groups carry the content hash; `similar` groups carry `sig` (size, mtime, inode per path). `--delete` skips any group whose kept file is missing or changed, and any file that no longer matches. A `hold` group has every path under `keep` and an empty `remove`, so the CLI never trashes it; the app moves a path to `remove` only when you tick it.
