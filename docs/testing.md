# Testing

> How to check a change: generated test media, the app over CDP, and the code before the change. Also the traps that made tests lie.

## npm test

One command runs every check side by side and prints one line each, with the full output of any that fails (`tools/test.mts`, about 45 s):

| Check        | What it proves                                                                                                                                                                                                                                   | Time  |
| ------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ----- |
| unit         | `tests/`: one test per fixed bug and the cases around it, no media or ffmpeg needed                                                                                                                                                              | <1 s  |
| types        | pyright on the Python, tsc on `src/` and `tools/`                                                                                                                                                                                                | ~15 s |
| damage check | `tools/verify_samples.py`: `samples/Damaged/` flagged, the rest sound                                                                                                                                                                            | ~15 s |
| clips        | `tools/verify_clips.py`: every test clip found in the right video, at the right time and mirroring                                                                                                                                               | ~40 s |
| ui           | `tools/test_ui.mts`: the app in a hidden window, 28 fixed steps (ticks, Trash all / Skip / Auto, sorting, folding, thresholds, zoom, a refused Trash, saving and reloading, a missing folder), each step's state against `tools/ui.expected.txt` | ~15 s |

- **Fast by default, full on demand.** The clip check keeps the fingerprints of the last run (ffmpeg is the slow part) but works out every clip match again, so a change to the matching code is always tested. `npm test -- --quick` runs only the damage check and the UI test, which CI uses where the full run would repeat Linux's. CI also leaves the clip check out (`--no-clips`) while the scanner, its clip tests and the workflows are as in the last release. `npm run test:full` fingerprints from scratch too; run it after a change to reading or fingerprinting.
- **README screenshots**: `npm run screenshots` opens the dev app (headed, port 9333, the repo-local cache), scans `samples/` with clips on and saves `results`, `videos` and `options` in light and dark into `screenshots/`. The folder box is set to `~/Pictures` before the shots so no home path is published. Retake them after a visible UI change.
- **The UI test is a snapshot.** After a deliberate UI change, `node tools/test_ui.mts --update` writes the new states; read the diff of `tools/ui.expected.txt` before committing it. A bug the safety net hides (one copy is always kept) changes nothing visible, so the steps aim at what the user would see. Checked: a planted bug that let auto-tick take mirrored copies failed 14 of 28 steps.
- **Headless by design.** The suite opens its window hidden (`DEDUPE_HIDDEN=1`, timers unthrottled) on port 9339, so it never drives a window someone is using. Checking a change by eye stays headed (Driving the app, below).
- **Every system**: `.github/workflows/test.yml` (on pull requests, and on pushes to `main` before `release.yml` publishes) runs the tests, a real Trash round trip (`tools/verify_trash.py`) and the build (the test media are cached until their scripts change) on macOS (Intel and Apple Silicon), Linux (x64 and arm64) and Windows. With `CI` set, the UI test does not compare file sizes, which differ between ffmpeg builds.
- **The packaged app**: `npm run build && node tools/test.mts --build` runs the UI test on `dist/` too, with a bare `PATH` (except on Windows) so it can only use what is bundled. CI also runs the damage check and the Trash round trip with the bundled Python and ffmpeg.
- **Needs** `npm run samples` and `tools/make_clipset.sh` once; both write into git-ignored folders.

## Heavy scan

`npm run test:heavy` (`tools/heavy_scan.mts`): the app in a hidden window (port 9340) scans `scratch/heavy-set` with clips and cropped clips on, from an empty cache (`scratch/heavy-cache`) and then warm: about 60 s cold, a few seconds warm. It fails as soon as the scan errors, when the options can be changed mid-scan, when no group shows before the scan ends, when the progress line stands still 30 s, when the warm scan finds other groups, or when the cold scan passes 120 s (the set has grown too big to run after every commit).

- **Why**: `npm test` checks results, not how a scan feels. A full library scan once sat on "Similar videos" for minutes: the clip step's ffmpeg passes reported nothing, and later one slow pair held the count still while the other threads went on. Unit tests and `samples/` alone never showed it; this set does (the old code stood still 30 s at "Finding clips inside longer videos").
- **A small chosen set, not a big one**: `samples/` (every case type) and five of `scratch/clipset-offcentre` (the long video, a corner crop, a mirrored crop, a 9:16 crop, and a clip with the same sound but another picture, which must not match), hard-linked so nothing is copied. A file that only repeats a covered case adds time, not findings.
- **Not the deep damage check**: it decodes all of each kept video and reports once per file, so the 123 MB long video alone stands still over 30 s.
- **When**: in the background after committing a scanner or app change; read its result before calling the change done.

## Unit tests: one per bug

Every bug fix adds a test in `tests/` (`test_<module>.py`, stdlib `unittest`) that fails on the code before the fix and passes after it, so the bug can't come back unseen. Mock ffmpeg and ffprobe output there, so it runs in milliseconds on every system:

```bash
python3 -m unittest discover -s tests
```

## Test media: generated, never borrowed

- **`npm run samples`** (`tools/make-samples.sh`) builds `samples/`. It holds copies, re-encodes, mirrored and trimmed copies, clips, a higher-bitrate clip, three videos chained by shared footage, .ts recordings with their copies, and `Damaged/` (cut, blotted, broken sound, a group where every copy is damaged). Re-run it after any Trash test.
- **One-off variants** go in `scratch/` (git-ignored). The scanner's cache goes there too: `DEDUPE_CACHE="$PWD/scratch/cache/videos.marshal"`. Nothing outside the repo is read.
- **`python3 tools/verify_samples.py`** runs the damage check on every sample: files under `samples/Damaged/` must be flagged, all others sound. It must end `all as expected`.
- **`tools/make_clipset.sh`** builds `scratch/clipset/` (9 clips of one 2-minute video: plain, sparse or dense keyframes, mirrored, letterboxed, recoloured, cropped, 9 s short, cut from a mirrored copy) `scratch/clipset-reframe/` (`r1` 9:16 and `r2` square, each the whole video re-cut; both expected at 0:00), `scratch/clipset-twohomes/` (a clip of a sharp video that a longer, blurrier video also holds: expected in the sharp one) and `scratch/clipset-trim/` (a keeper trimmed shorter than the copy it replaces, plus a clip of it). **`python3 tools/verify_clips.py`** scans both cold and warm in a cache of its own, checks each clip is found in the right video at the right time and mirroring, and prints the times. It must end `all as expected`; run it on the old code too to compare times.

## Making test media that tests what you think

| Trap                                  | What happened                                                                                                  | Do this                                                                                                                                                       |
| ------------------------------------- | -------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Uniform or repeating footage          | A 12 s clip of a zooming Mandelbrot also fitted 12 s later, so the "too uniform to place" guard rejected it    | Footage that changes every second (`mandelbrot` with `hue=h=t*5` and `noise`, or `testsrc2`); pick a clip length where no second position fits (19 s of 30 s) |
| x264's default keyframe interval      | 250 frames is 10 s: a 30 s video has 3 keyframes, too few for the clip step                                    | `-g 50` (2 s) for clip and trim tests; clips with fewer than 3 are read in full (`clipset-fewkeys`)                                                           |
| Damage too heavy                      | A 200 KB blot or a 60% cut stops the copy matching at all, so the keeper choice is never tested                | Blot about 3,000 bytes (`0xFF`) or cut to 93–99%; date the damaged copy older (`touch -t 202001010000`) so `quality()` would otherwise prefer it              |
| A false-group test that shares motion | Two "screen recordings" scrolling on the same timing matched at diff 7.5; with independent scrolling, none did | Give look-alikes independent motion, or the test proves only that identical motion matches                                                                    |
| .ts recordings                        | A cut that isn't on a packet boundary gives a different file from a real recording                             | Cut with `tail -c`/`head -c` on 188-byte boundaries; joining mid-stream gives the real start-up errors                                                        |
| Damage only in the sound              | Muxing a pre-broken AAC stream fails (`Error parsing ADTS frame header`)                                       | Overwrite audio packets in a clean file, found with `ffprobe -select_streams a:0 -show_entries packet=pos,size`                                               |
| Touching a scanned file               | A `touch` on one part made Merge refuse its group ("changed or went missing since the scan")                   | Never change a scanned file to test something else. To reseed, trash the folder, copy it fresh and rescan                                                     |
| Merge parts all the same size         | Every part at 640×360 joins mid-way, so the rule "the sharpest part plays" is never tested                     | Make one part sharper (1280×720), placed inside a longer, lower-resolution part, and mirror one part                                                          |

## Traps across systems

| Trap                          | What happened                                                                                                           | Do this                                                                                    |
| ----------------------------- | ----------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------ |
| A message that expires        | The UI test's last step expected the message of the step before; on a loaded machine its 3.5 s had passed               | Clear what a step doesn't assert before it runs                                            |
| A failed scan in the UI test  | It showed only as a missing `dedupe-report.json`                                                                        | The test now prints the app's log; read that first                                         |
| Another Python on macOS       | The app put Homebrew and python.org before every `PATH`, so on CI it ran one without numpy                              | Usual folders go first only for Finder's bare `PATH`                                       |
| ffmpeg builds differ          | Generated files differ in size from machine to machine                                                                  | With `CI` set, the UI test does not compare sizes                                          |
| Stream-cut AAC                | Cutting test media mid-stream left broken audio, which the damage check rightly rejected, so the clip was never offered | Make clip test media silent (`-an`) when sound isn't what is tested                        |
| `./script.sh` in package.json | npm on Windows runs it with cmd, which can't                                                                            | `bash tools/...`, and `.gitattributes` keeps LF endings                                    |
| Ubuntu's numpy                | `python3-numpy` on 24.04 is 1.26; the scanner needs 2                                                                   | Install with pip                                                                           |
| No `fork`                     | Windows workers are spawned with a copy of the index                                                                    | On a Mac, set `runtime.CAN_FORK = False` on a set of 2,000+ videos and compare the results |

A Linux run without CI: Docker `ubuntu:24.04`, a copy of the sources (never the Mac's `node_modules`), a non-root user and `xvfb-run`.

## Comparing with the code before the change

- **Groupings**: run the old code from a detached worktree with its own cache on the same `samples/`, run the new code, and diff the `--text` output with paths stripped. Only the intended groups may differ.

  ```bash
  git worktree add --detach scratch/wt-old HEAD
  (cd scratch/wt-old && DEDUPE_CACHE="$PWD/../cache-old/videos.marshal" python3 src/scanner/dedupe.py ../../samples --text --clips) > scratch/before.txt
  git worktree remove --force scratch/wt-old
  ```

- **Speed**: `DEDUPE_CACHE=... python3 tools/bench.py --size 20` on the repo-local cache; `same result` must say `yes`.

## Driving the app over CDP

- Start it with the repo-local cache on port 9333 (`npm run compile && npx electron . --remote-debugging-port=9333`). Use a small Node script with `Runtime.evaluate` and `awaitPromise: true`.
- **A scan from a script**: set `$("root").value`, then `await scan()`. When nothing appears, read `$("log").textContent`: a scanner crash shows only there (an old-format cache file once crashed `filecache.get()` this way).
- **A long list**: fetch `samples/dedupe-report.json`, repeat its groups 100 times and pass it to `show()`. That gives 900 groups without generating files.
- **Window size**: Electron doesn't support `Browser.getWindowForTarget` / `setWindowBounds`, and `Emulation.setDeviceMetricsOverride` changes the geometry under the page, so measurements taken with it are wrong. To simulate a resize, set `document.body.style.width` and `dispatchEvent(new Event("resize"))`.
- **Wait for the list to settle** before measuring after a big scroll: `content-visibility` draws groups and their heights change for a few hundred ms. An early "drift" reading was the measurement, not the app.
- **A tool that drives the app** uses `tools/appdriver.mts` (`start`, `connect`, `stop`). Close the DevTools socket and stop the app in a `finally`: `process.exit()` inside the `try` skips it and left the app running, and an open socket keeps Node from exiting.
- **Restart Electron after changing `main.ts` or `preload.ts`**: a page reload only reloads `app.ts`. An old main process answering the new page once showed "Merged undefined groups".
- **A native message box hangs `Runtime.evaluate`**: `confirm()` in the page, or a main-process dialog such as the one offered when saved results load, blocks until someone clicks. Set `window.confirm = () => true` first, and move saved reports aside (`scratch/old`) rather than loading them. If it hangs anyway, restart the app.
- **The merge dialog** (`<dialog>`, modal): call `askMerge([gi])`, set the `#mbody [data-mg]` boxes and `#mtrash`, then call `mergeDlg.close("go")` to merge or `close("")` to cancel.
- **`inert` blocks the user, not a script**: `el.click()` still fires on an inert control, so check `.inert` (or `elementFromPoint`) rather than clicking.
