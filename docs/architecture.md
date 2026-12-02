# Architecture

> Files, data flow, and the report and plan formats

## Files

```
src/scanner/dedupe.py       # the scanner's entry point: options, the scan in order, --delete (CLI; the app runs it)
src/scanner/runtime.py      # progress lines, thread and process pools, running ffmpeg, the numpy helpers
src/scanner/exact.py        # byte-for-byte duplicates: walk, size, head+tail and full hash, byte compare
src/scanner/naming.py       # which file name reads like the original (dictionary, family words, copy marks)
src/scanner/media.py        # reading one video or image: probe, frames, sound, fingerprint, keyframes
src/scanner/fpcache.py      # the fingerprint cache file (videos.marshal): load, save, prune
src/scanner/library.py      # fingerprinting a scan's videos and images through the cache
src/scanner/similar.py      # videos and images that show the same thing, grouped, best copy first
src/scanner/clips.py        # clips of a longer video (keyframes, exact times, sound) and shared footage
src/scanner/exactframes.py  # frames at exact times for the clip check, several times from one seek where that gives the same frames
src/scanner/present.py      # showing groups: text lines, links, tags, the JSON report
src/scanner/pipeline.py     # the video and image steps of a scan, from fingerprints to groups
src/scanner/plan.py         # dedupe-plan.json and dedupe-report.json
src/scanner/trashing.py     # the Trash step: re-verify every file, then hand it to recycle.py
src/scanner/merge.py        # joining a group of videos sharing footage into one re-encoded video
src/scanner/aftertrash.py   # after the Trash: forget trashed files in the caches, take them out of the report and plan
src/scanner/recycle.py      # moving files to the system Trash or Recycle Bin
src/scanner/platforms.py    # file locks, low priority and console encoding per system
src/scanner/edit_plan.py    # writes the app's ticks into dedupe-plan.json before --delete
src/scanner/clipvote.py     # clip voting with numpy, from a flat keyframe index
src/scanner/scancache.py    # whole-library results (clip vote, video and image matching), kept while their inputs are unchanged
src/scanner/vidmatch.py     # video matching's frame test with numpy, a batch of videos at a time
src/scanner/imgmatch.py     # image matching's candidate pairs with numpy, all at once
src/scanner/picturehash.py  # the picture hash (and its zoomed-in forms) with numpy, a batch of frames at a time
src/scanner/soundclip.py    # where a clip sits in a longer video by its sound (loudness timeline, voted)
src/scanner/overlaps.py     # videos that share part of their footage (with --clips)
src/scanner/leadin.py       # where a video's keyframes sit (lead-in, all of them), from the MP4 header or ffprobe
src/scanner/verify.py       # damage check for the copy a similar group keeps
src/scanner/filecache.py    # per-file results kept across scans; the marshal read/write every cache uses
src/app/main.ts             # Electron main process
src/app/preload.ts          # window.api bridge (contextBridge)
src/app/index.html          # the page: markup and <style>
src/app/app.ts              # the page's script (src/app/index.html loads out/app.js; script-src 'self')
out/                        # src/app/*.ts compiled by npm run compile (git-ignored)
tools/make-samples.sh       # builds samples/ with ffmpeg
tools/build.mts             # npm run build: the app for this system, with vendor.mts and installer.mts
tools/vendor.mts            # Python, numpy and ffmpeg into the built app, pinned in vendor.json
tools/installer.mts         # the .dmg, setup .exe (installer.iss) or .deb a release offers
src/app/types.d.ts          # the report, plan choices and window.api shapes, for the type check
pyrightconfig.json, tsconfig*.json   # pyright on the Python; tsc on the main process, the page and the tools
tests/                      # unit tests, one per fixed bug (docs/testing.md)
tools/test.mts              # npm test (docs/testing.md)
tools/bench.py              # short old-vs-new speed test on a cache slice (docs/performance.md)
samples/                    # test duplicates (git-ignored)
screenshots/                # reference screenshots of the UI
dist/                       # npm run build output (git-ignored)
```

## Data Flow

```
src/app/app.ts ──api.scan──▶ src/app/main.ts ──spawn──▶ python3 src/scanner/dedupe.py ROOT --flags
                                              │ stderr: log + "@progress" lines
                                              │ stdout: report JSON
                                              ▼
                      ROOT/dedupe-report.json   (what the app shows)
                      ROOT/dedupe-plan.json     (what --delete acts on)

src/app/app.ts ──api.saveChoices──▶ src/app/main.ts: ticks, folds, view settings saved into dedupe-report.json
src/app/app.ts ──api.del(choice)──▶ src/app/main.ts ──▶ edit_plan.py (ticks → plan)
                                          ──▶ dedupe.py --delete PLAN (re-verify, Trash)
```

- **The log** is what a user reads and pastes into a bug report, so it is written in plain sentences (`note()` and `warn()` in `runtime.py`), one step per line, with indented lines for detail. A line starting `Warning:` or `Error:` is coloured by the app, which also stamps each line with the time. An unexpected failure prints its traceback and then an `Error:` line saying whether files were changed (`crash_line()`); the app shows that last line as its error.
- **Progress**: with `DEDUPE_PROGRESS=1`, the scanner prints `@progress<TAB>phase<TAB>n<TAB>total<TAB>path` on stderr, `@step<TAB>n<TAB>m<TAB>name` as each main step starts ("Step n of m" in the app), and `@groups<TAB>json` for each batch of groups that is final before the scan ends (shown as a preview: `docs/app.md`, "Results while scanning"). `src/app/main.ts` batches log and progress lines and sends the newest once per frame. Every step that can run for minutes reports its own phase, the clip step's ffmpeg passes included (exact times, to the frame, by sound): a step without one leaves the last line on screen, and a large scan looked stuck after "Similar videos". Each pass also prints its `0 / n` as it starts, and the clip step's silent setup has its own line (the `Indexing keyframes` step, the `Indexing sound` phase): before them the previous pass's `100%` stayed up for 20 s or more.
- **Saved results**: choosing a folder that has both JSON files offers _Load saved results_ (groups, ticks, settings), _Start fresh_ (keeps the settings on screen, no scan) or _Cancel_.
- **Older saved results**: a report that lacks something the current scanner writes is offered as _Update and load_ instead. `src/app/main.ts` runs each entry of `MIGRATIONS` whose `needs(report)` is true, writes the updated report over the old one, then shows it; ticks and settings carry over. There are no version numbers: when the report gains a field, add a migration that detects its absence and fills it in, in the same change.
- **Gentle mode** (Options → "High performance" off): fewer jobs and I/O threads, lower process priority.

## Fail Safe

Every check that guards a removal fails safe: when it cannot answer, the file stays and nothing is ticked. A failed check is never read as a pass.

| Where                                | Unsure case                                                                             | Safe result                                                                                        |
| ------------------------------------ | --------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------- |
| `verify.damage()`                    | ffmpeg can't run, the read times out, any error-level line, an exit code                | the file is "not proven sound"; only a clean read to the end is sound                              |
| fingerprint cache (`videos.marshal`) | unreadable, truncated, of another version or settings; the old `videos.json` unparsable | `{}`: every file is fingerprinted again; a failed save keeps the old file whole                    |
| `filecache` (hashes, verdicts)       | cache unreadable, or the file changed (size, mtime, ctime or inode)                     | the result is worked out again from the file                                                       |
| `verify.check()`                     | file unreadable, verdict cache unreadable                                               | "not checked", or read again; a verdict that isn't final (timeout, no ffmpeg) is never cached      |
| `lead()` / `find_clips()`            | the would-be keeper is not proven sound                                                 | it drops behind every sound copy; a clip never goes into an unsound long video                     |
| `safe_keep()` → plan                 | the kept copy is damaged or was never checked                                           | the plan group removes nothing (like a `hold` group), and it doesn't count toward reclaimable      |
| `sure()` in the app                  | `keep_damage` set or `keep_checked` false (an old report included)                      | nothing in the group is auto-ticked; the kept copy shows Damaged or Not checked, never Recommended |
| `--delete`                           | a file changed since the scan                                                           | skipped (re-verified against size, hash or signature)                                              |
| `--merge`                            | a part changed, a join can't be lined up, the result is short, long or not sound        | that group is not merged; its half-written file goes to the Trash; the parts are never touched     |
| Cancel                               | a check was interrupted                                                                 | the scan stops; finished verdicts are kept, interrupted ones are never cached                      |

The user can still choose: ticking a copy in the app is their decision and is carried out.

## Platforms

Everything that differs between systems sits in a few places:

| What                     | macOS                                                                     | Linux                                      | Windows                                   | Where                   |
| ------------------------ | ------------------------------------------------------------------------- | ------------------------------------------ | ----------------------------------------- | ----------------------- |
| Trash                    | Finder (`~/.Trash` if it can't be asked)                                  | `gio trash`                                | `IFileOperation`                          | `recycle.py`            |
| File locks, low priority | `flock`, `nice`                                                           | `flock`, `nice`                            | `msvcrt.locking`, below-normal class      | `platforms.py`          |
| Matching workers         | forked                                                                    | forked                                     | spawned, each with a copy of the index    | `runtime.shared_pool()` |
| Python the app runs      | built app: its own; from source: `python3`, Homebrew and python.org first | built app: its own; from source: `python3` | built app: its own; from source: `python` | `src/app/main.ts`       |
| Cancel                   | SIGINT to the process group                                               | the same                                   | `taskkill /T /F`                          | `src/app/main.ts`       |
| Thumbnails               | `qlmanage`                                                                | ffmpeg                                     | ffmpeg                                    | `thumbCommand()`        |

- **Windows never deletes for good.** With "allow undo" alone, Windows deletes outright what the Recycle Bin can't hold (network or removable drive, file too big). The progress sink in `recycle.py` refuses such an item before it is touched.
- **No fallback on Linux.** Moving a file into a folder of our own would not be the desktop's Trash, so without `gio` the file stays.
- **Windows Cancel is a hard stop**: there is no SIGINT to send. The cache is written by rename, so it can't be corrupted; only what was read since the last periodic save is read again.
- **On Windows** the cache's `ctime` is the creation time, so an edit that keeps size and modification time is not noticed by the caches. The Trash step still re-reads every file.
- **No dictionary file** (Windows, some Linux installs): names are compared by the other naming rules only.

## window.api (src/app/preload.ts)

| Call                                       | Does                                                                                                                            |
| ------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------- |
| `pick()`                                   | folder picker; resolves to a path or nothing                                                                                    |
| `saved(root)`                              | `{none}`, `{fresh}`, `{report, missing}`, `{error}`, or `{}` when cancelled                                                     |
| `scan(root, flags, settings)`              | runs the scanner; resolves to the report                                                                                        |
| `cancel()`                                 | stops a running scan: SIGINT to its whole process group (workers and `ffmpeg` too), SIGKILL after 15 s; repeat calls do nothing |
| `saveChoices({ticks, view, folds})`        | stores `{path: ticked}`, the folded groups and the view settings in the report                                                  |
| `merge(groups)`                            | joins each listed overlap group into one video; `{report, missing, merged, failed, cancelled}` or `{error}`                     |
| `mergePreview(groups)`                     | what merge would make of each group (`--merge --preview`), for the dialog; `{groups, failed}` or `{error}`                      |
| `del(choice)`                              | `{groupIndex: {keep, remove}}` → plan → Trash                                                                                   |
| `thumb(path)`                              | thumbnail PNG path, cached; newest request first                                                                                |
| `open(path)`, `reveal(path)`, `copy(text)` | default app, file manager, clipboard                                                                                            |

## Report Format (dedupe-report.json)

```jsonc
{
  "root": "/abs/folder",
  "files_scanned": 1234,
  "reclaimable_bytes": 123456, // the suggested removals only
  "groups": [
    { "kind": "exact", "size": 1048576, "count": 3, "reclaimable": 2097152, "keep": ["/abs/a.jpg"], "remove": ["/abs/a (1).jpg", "/abs/b/a.jpg"] },
    {
      "kind": "similar",
      "media": "video", // or "image"
      "hold": false, // true: a keep-both group (a sharper clip, or shared footage)
      "overlap": false, // true: videos sharing part of their footage, chained
      "merged": false, // true: keep is a video merged from the others (clip_at: their place in it)
      "keep": "/abs/x.mp4",
      "keep_info": "640x360  h264  0:40  6.9 MiB  1.4 Mb/s",
      "keep_size": 7182336,
      "keep_damage": null, // or why it is not proven sound
      "keep_checked": true, // false: never checked, so nothing is removed
      "keep_place": null, // with overlap: [start, end] of the kept video on the group's timeline
      "remove": [
        {
          "path": "/abs/y.mp4",
          "distance": 2.3,
          "mirrored": false,
          "cropped": false, // a clip that shows less of the picture than the long video
          "sharper": false,
          "place": null, // with overlap: [start, end] on the group's timeline, the earliest start 0
          "clip_at": [5.0, 20.0],
          "sound": 0.97,
          "damage": null, // known only for copies that were checked
          "size": 5169152,
          "info": "960x540  h264  0:15  4.9 MiB  2.8 Mb/s",
        },
      ],
      "reclaimable": 5169152,
    },
  ],
  "ui": {/* the app's settings: as scanned, then sort, thr and sure as last set */},
  "ticks": { "/abs/y.mp4": true }, // added by the app
  "folds": { "all": false, "flip": [3, 7] }, // added by the app: group numbers folded away from "all"
}
```

- `info` / `keep_info` fields are separated by two spaces: video `resolution codec length size bitrate`, image `resolution format size`. The app splits on that.
- A `hold` group keeps every file: a sharper clip with its long video, or (with `overlap`) videos sharing footage. Nothing in it is suggested for removal.
- `damage` is `null` for a copy never checked: only would-be keepers are read (docs/scanner.md, "Damaged files").

## After the Trash

The results stay on screen; only what was trashed leaves them. `trashing.apply_plan()` hands the files it actually moved (those no longer on disk) to `aftertrash.py`:

- `forget_cached()` drops those paths from `videos.marshal` and every per-file cache (`PER_FILE_CACHES`: hashes, verified, clipchecks, soundchecks, framehashes), and with them every field another file holds about them (`FileCache.forget()`: a clip check names its long video in the field). A group trashed down to one copy leaves only that copy's own results, which the next scan reuses. Files skipped or still on disk keep their entries. The whole-library caches (`scancache.py`) are left alone: their key covers every input, so a rescan runs those steps again anyway.
- `drop_trashed()` takes the paths out of `dedupe-plan.json` and `dedupe-report.json` group for group: a group left with fewer than two files goes, and so does a similar group whose lead file (`keep`) went, since the others were measured against it rather than against each other. An exact group that lost its keeper keeps its first remaining copy. Saved ticks of trashed files go; saved folds are renumbered. Both files are written in full before either is swapped in.
- `--delete` prints `{"results_updated": true|false}`. `false` (no report beside the plan, unreadable, or not matching the plan group for group) changes neither file: the app clears the results and asks for a rescan, as before. `true`: `main.ts` reads the report back and the app shows it with the saved ticks and folds.

```mermaid
sequenceDiagram
  participant A as app.ts
  participant M as main.ts
  participant P as dedupe.py --delete
  A->>M: saveChoices (now, not debounced), then del(choice)
  M->>P: edit_plan.py, then --delete PLAN
  P->>P: re-verify, trash, forget_cached, drop_trashed
  P-->>M: {"results_updated": true}
  M->>M: read dedupe-report.json
  M-->>A: {ok, report, missing}
  A->>A: show(report)
```

## Plan Format (dedupe-plan.json)

Same groups, same order. `exact` groups carry the content hash; `similar` groups carry `sig` (size, mtime, inode per path). `--delete` skips any group whose kept file is missing or changed, and any file that no longer matches. The signature has no ctime, and an edited file's mtime can be set back (`touch -r`), so the kept file of a `similar` group is also looked up in the damage cache, which is keyed by ctime too (`verify.changed_damage()`): no verdict for its current state means it changed, and every frame is read again; not sound skips the group. A verdict for its state, whatever it says, lets the group go: the file is as it was checked, and the user may have chosen to keep it. Not on Windows: `os.stat` there has no change time (`st_ctime` is the creation time), so an edit with its mtime set back is not seen; reading every kept file again on every Trash step instead would cost a full decode each. A `hold` group has every path under `keep` and an empty `remove`, so the CLI never trashes it; the app moves a path to `remove` only when you tick it.
