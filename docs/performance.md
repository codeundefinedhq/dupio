# Performance

How the slow steps are made fast, and how to test a speed change.

## Testing a speed change: short runs only

- **About a minute per run, never more.** Compare old and new code on a small slice of real data, not on the whole library.
- **Use `tools/bench.py`.** It takes a slice from the fingerprint cache, runs each stage with the old code (`--old`, default `HEAD`) and the new code in fresh processes, and prints the times and whether the results match:

  ```bash
  python3 tools/bench.py                    # every stage, working tree vs HEAD
  python3 tools/bench.py sim clips          # only some stages
  python3 tools/bench.py --size 2000 clips  # a smaller slice
  ```

  Stages: `sim` (matching similar videos), `clips`, `images`, `cache` (one save). The default slice is 3,000 videos and 12,000 images.

- **`same result` must say `yes`** unless the change was meant to change results. A speedup that changes results is a bug.
- The slice is a run of videos of neighbouring lengths, so real duplicate pairs stay together. A random sample would lose them.
- Never run the old code on the full library to compare: the old clip step takes 20+ minutes there.

## numpy: required

`clipvote.py`, `vidmatch.py` and `imgmatch.py` do the heavy loops with numpy (2.0+, for `bitwise_count`). There is no plain-Python copy of them: a scan that would match similar videos or images without numpy stops before reading anything and prints the install command (`python3 -m pip install numpy` for the Python the app runs). Byte-for-byte scans and the Trash step don't need numpy.

**Which Python the app runs**: `main.js` puts `/Library/Frameworks/Python.framework/Versions/Current/bin`, `/opt/homebrew/bin` and `/usr/local/bin` before the inherited `PATH`. An app opened from Finder gets a bare `PATH`, where `python3` is macOS's own 3.9: slower, and without the user's packages.

Rules the numpy code keeps so results match the original Python (`tools/bench.py --old origin/main`):

- Same order as the loop wherever order decides a tie (votes, first sightings, the 8 offsets tried).
- `np.round` rounds half to even, like `round()`.
- Float compares near a threshold stay in Python when numpy's own maths could differ in the last bit (the image aspect test uses `math.log`).
- No `np.unique` on big arrays: in numpy 2.5 it uses a hash table that took 8 s where sort-and-drop-repeats takes 0.1 s.

## What makes each step fast

| Step                      | How                                                                                                                                                                                           |
| ------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Listing files             | one walk, shared by the media step and the byte-for-byte step (two walks lstat'd every file twice: a 40k-file scan 0.87 s → 0.51 s)                                                           |
| Reading videos and images | `ffmpeg` over `--jobs` processes (every core)                                                                                                                                                 |
| Damage check              | only the copies about to be kept; keyframes only for h264/HEVC, 1/8-size decode without IDCT for the rest; ffmpeg killed at the first damage line; biggest files first; cached per file state |
| Matching similar videos   | `--jobs` forked processes sharing the videos; numpy runs the 12-frame test on a whole window of candidates at once, and only pairs that pass get the full check                               |
| Finding clips             | `--jobs` forked processes sharing one index (not 16 copies of ~800 MB); numpy casts a clip's votes in bulk from flat arrays                                                                   |
| Matching similar images   | numpy finds every hash-close pair at once, then grouping runs in order as before                                                                                                              |
| Cache saves               | `json.dumps` (C encoder, ~5x faster than `json.dump`); no re-read of the ~200 MB file while no other scan has written it; saves every 30 s while reading, not every 50 files                  |
| Exit                      | `os._exit` after flushing: freeing every fingerprint one by one took ~3 s after each scan and each Cancel                                                                                     |

Parallel steps use processes only for sets of 2,000+ items: for fewer, starting workers costs more than it saves. Workers are forked so they share what the main process built; forking a big scan takes about a second.

## Caches

Every step that reads file contents or runs ffmpeg is cached, so a second scan of an unchanged folder reads almost nothing. Per-file results are dropped the moment the file changes.

| Step                                            | Cache                                      | Key                        | Measured                                                                                                                             |
| ----------------------------------------------- | ------------------------------------------ | -------------------------- | ------------------------------------------------------------------------------------------------------------------------------------ |
| Video and image fingerprints, clip keyframes    | `videos.json`                              | size, mtime, inode         | see the table below; a cached video without `off` is checked once: MP4-family header read in ~0.4 ms (`leadin.py`), else one ffprobe |
| Head + tail hash (stage 2), full hash (stage 3) | `hashes.json` (`filecache.py`)             | size, mtime, ctime, inode  | 3 x 300 MB: 0.90 s cold, 0.18 s warm                                                                                                 |
| Byte-for-byte compare (stage 4)                 | `hashes.json`: each proven-identical set   | the same, for every member | a new copy is compared with one known member, not the whole set                                                                      |
| Damage check                                    | `verified.json` (`filecache.py`)           | size, mtime, ctime, inode  | a rescan reads none of the files it checked                                                                                          |
| Thumbnails                                      | Quick Look PNGs in `$TMPDIR/dedupe-thumbs` | path, size, mtime          |                                                                                                                                      |

All three live beside `$DEDUPE_CACHE` (default `~/.cache/dedupe/`). Saves merge into the file under a lock, so two scans at once keep each other's results, and a Cancel keeps what finished.

Not cached, and why:

- **Listing the folders**: it is what finds new and changed files.
- **Matching** (similar videos, clips, images): a few seconds, and the result depends on the whole set of files and the current settings.
- **The Trash step's re-verify** (`--delete`): it always re-reads every file. A cache there could let a changed file be trashed, which breaks rule 2.

ctime is in the key because it moves on every write and no tool can set it back. A file edited in place with its mtime restored (`touch -r`) is still read again; this was tested.

## Measured (16-core Mac, real cache)

| Stage                   | Original                  | Now       | Data                 |
| ----------------------- | ------------------------- | --------- | -------------------- |
| Matching similar videos | 67.8 s                    | 3.6 s     | all 26,943 videos    |
| Finding clips           | 18.2 s                    | 1.3 s     | 3,000-video slice    |
| Matching similar images | 11.2 s                    | 4.3 s     | all 51,203 images    |
| One cache save          | 17.5 s                    | 3.3 s     | 119k entries, 187 MB |
| Cancel                  | 11 s; a second click hung | 0.3–2.5 s | mid-scan             |

## Cancel

The app runs the scanner in its own process group and sends SIGINT to the whole group, so workers and `ffmpeg` stop too. The scanner ignores further SIGINTs while it saves the cache and exits. The app sends SIGKILL if the scanner is still running after 15 s. The cache file is written to a temp file and renamed, so a kill can't corrupt it. A Cancel during the cache load (one C call, ~3 s) takes effect when the load ends.
