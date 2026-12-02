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

  Stages: `sim` (matching similar videos), `clips` (clips and partial overlaps), `images`, `cache` (one save). The default slice is 3,000 videos and 12,000 images, from the middle of the library by length; a `--size` past the library's count takes all of it. The old side runs every module of `--old`, not only `dedupe.py`.

- **No library at hand** (a fresh checkout): `python3 tools/synth.py` writes a synthetic cache to `scratch/synth/videos.json`, 20,000 videos (near-copies, mirrored copies, clips, partial overlaps) and 40,000 images (near-copies), the same on every run. Point the bench at the `.marshal` path beside it, which converts the JSON once: `DEDUPE_CACHE="$PWD/scratch/synth/videos.marshal" python3 tools/bench.py`. The `.json` path itself gives an empty slice. Its hashes are random, so its buckets are more even than a real library's: use it to compare old and new, not to predict a real scan.
- **`same result` must say `yes`** unless the change was meant to change results. A speedup that changes results is a bug.
- The slice is a run of videos of neighbouring lengths, so real duplicate pairs stay together. A random sample would lose them.
- Never run the old code on the full library to compare: the old clip step takes 20+ minutes there.
- **The clip stage on synthetic data times the wrong thing**: the synthetic paths don't exist, so every exact-time candidate starts an ffmpeg run that fails and is not cached, and `tools/bench.py` hits its 300 s timeout (leaving its pool workers running). Time the vote alone instead: build `clip_index()` from the synthetic cache, run `_clip_finds()` on 20–60 sampled videos under `cProfile`, and compare old and new code in two processes on the same sample, pickled results equal.
- **Profile before changing anything**: the clip vote's cost sat in one place each time (sorting every keyframe pair in Python, 94%; a set rebuilt per candidate, 89% with cropped clips), not where the loop looked heavy.

## numpy: required

`clipvote.py`, `vidmatch.py` and `imgmatch.py` do the heavy loops with numpy (2.0+, for `bitwise_count`). There is no plain-Python copy of them: a scan that would match similar videos or images without numpy stops before reading anything and prints the install command (`python3 -m pip install numpy` for the Python the app runs). Byte-for-byte scans and the Trash step don't need numpy.

**Which Python the app runs**: on macOS, an app opened from Finder gets a bare `PATH`, where `python3` is macOS's own 3.9: slower, and without the user's packages. There `src/app/main.ts` puts `/Library/Frameworks/Python.framework/Versions/Current/bin`, `/opt/homebrew/bin` and `/usr/local/bin` first. A fuller `PATH` (started from a terminal, or CI) keeps its own order, with those folders after it.

Rules the numpy code keeps so results match the original Python (`tools/bench.py --old origin/main`):

- Same order as the loop wherever order decides a tie (votes, first sightings, the 8 offsets tried).
- `np.round` rounds half to even, like `round()`.
- Float compares near a threshold stay in Python when numpy's own maths could differ in the last bit (the image aspect test uses `math.log`).
- No `np.unique` on big arrays: in numpy 2.5 it uses a hash table that took 8 s where sort-and-drop-repeats takes 0.1 s.

## What makes each step fast

| Step                      | How                                                                                                                                                                                                                                                                                                                                   |
| ------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Listing files             | one walk, shared by the media step and the byte-for-byte step (two walks lstat'd every file twice: a 40k-file scan 0.87 s → 0.51 s)                                                                                                                                                                                                   |
| Reading videos and images | `ffmpeg` over one process per core; the 12 frames come from one ffmpeg that seeks once per run of frames with no keyframe between them (see below); one ffprobe per video gives the stream facts and the first 15 s of packets (the lead-in), and `--clips` reuses its length: every ffmpeg or ffprobe start costs about 80 ms of CPU |
| Checking for damage       | only the copies about to be kept; keyframes only for h264/HEVC, 1/8-size decode without IDCT for the rest; ffmpeg killed at the first damage line; biggest files first; cached per file state                                                                                                                                         |
| Matching similar videos   | forked processes, one per core sharing the videos; numpy runs the 12-frame test on every candidate pair of a batch of videos at once, and only pairs that pass get the full check                                                                                                                                                     |
| Voting for clips          | forked processes, one per core sharing one index (not 16 copies of ~800 MB); numpy casts a clip's votes in bulk from flat arrays, once per video for both clips and partial overlaps; the index is sorted band by band with numpy's radix sort                                                                                        |
| Clips placed by sound     | every crop window hashed from one running-sum image per frame, in numpy batches; windows ranked on numpy bits; the clip and the long video decoded at the same time (36.7 s → 8.6 s on the off-centre set)                                                                                                                            |
| Matching similar images   | numpy finds every hash-close pair at once (each band value looked up in a table, not searched for), then grouping runs in order as before                                                                                                                                                                                             |
| Cache loads and saves     | `marshal` instead of JSON, garbage collector off while loading (see "The fingerprint cache file"); no re-read of the file while no other scan has written it; saves every 30 s while reading, not every 50 files                                                                                                                      |
| Exit                      | `os._exit` after flushing: freeing every fingerprint one by one took ~3 s after each scan and each Cancel                                                                                                                                                                                                                             |

Parallel steps use processes only for sets of 2,000+ items: for fewer, starting workers costs more than it saves. Workers are forked so they share what the main process built (Windows can't fork: there each spawned worker gets a copy); forking a big scan takes about a second. `fork_pool()` calls `gc.freeze()` first: without it, each worker's first garbage collection walked every object it inherited and copied each memory page it touched, 1.2 s of a 1.9 s match of 20,000 videos.

## Reading a video's 12 frames

```mermaid
flowchart LR
  F["fingerprint()"] --> P["probe(): one ffprobe<br/>facts, lead-in, keyframes in 15 s"]
  F --> K["leadin.mp4_keyframes()<br/>every keyframe, MP4 header"]
  P & K --> G["seek_groups(): runs of times"]
  G --> A["frames_at(): one ffmpeg,<br/>one input per run"]
```

- **Where it lives**: `seek_groups()` and `frames_at()` in `media.py`, keyframe times from `leadin.mp4_keyframes()` (MP4, MOV, M4V, 3GP header: `stss` and `stts`) or from `probe()`'s first 15 s of packets for other formats.
- **Why**: a seek decodes from the keyframe before the time asked for. With x264's default 250-frame keyframe spacing (about 10 s) and 12 samples over a 20 s video, six seeks each decoded most of the same 10 s again. Now a time with no keyframe between it and the time before joins that run: the input seeks to the run's first time and decodes on, and `select` picks the first frame at or after each later time.
- **Stream formats** (.ts and the rest of `verify.STREAM`) seek `STREAM_PREROLL` (10 s) early, so a time less than 10 s after the one before always joins its run: decoding on costs less than another 10 s preroll.
- **Same frames as a seek of its own**: each later time is where its own seek would cut (`-ss` and the .ts trim are both in whole ms), less 0.1 ms so a frame exactly on it counts, as trim's `>=` does. Using the unrounded seek time picked the next frame on 14 of 40 test videos. Every hash on the samples, 40 generated 1080p videos and 6 edge cases (0.5 fps, open-GOP HEVC, VP9 WebM, MKV without sound, a 150 s .ts, times exactly on frames) is byte-identical to one seek per time. The sound around each frame differs by at most 0.002 (log10 RMS) where AAC is decoded on instead of after a seek; old against new correlates at 1.00.
- **`trim=end` before `select`**: behind `select` alone ffmpeg decoded each grouped input to the end of the file (377 of 427 frames for one run); a trim 1 s past the run's last time stops it.
- **When a run comes back short** (two times on one frame below 1 fps, or no frame within that 1 s), `frames_at()` tries again with a seek per time, then without sound, then one ffmpeg per frame.
- **Header times are decode-order times**, within a frame of ffprobe's on every sample. They only decide which times share a seek, never which frame is picked: a wrong guess costs decoding, not a different frame.

## Slow passes are options

A pass that stays slow after caching and the speed work above is an option the user turns on, not a cost every scan pays (see "Slow passes are options" in docs/performance.md): a checkbox in the app's Options with a short line on what it costs, and a scanner flag. _Find clips in longer videos_ (`--clips`) is one: it reads every video's keyframes and decodes the long videos at exact times. _Also find cropped clips_ (`--cropped-clips`) is another: it decodes both videos for every clip the pictures did not place (8.6 s for the 8 clips of the off-centre test set, against 0.3 s without it). _Check every frame for damage_ (`--deep-damage-check`) is a third: it decodes all of each H.264/HEVC copy about to be kept (18.3 s instead of 0.61 s for a 2-minute 720p video). Skipping a pass finds less, never more: nothing it would have checked is treated as checked.

## Measured and left as they are

- **ffprobe start-up is the cost, not the reading.** One ffprobe run costs about 45 ms before it reads a byte (a bare process costs 4 ms), and about 6 ms per file at 16 at once, CPU-bound: more threads don't help. So the rule is fewer processes per file: read what a header holds in Python (`leadin.py`), or ask one ffprobe for everything at once.
- **Hashing whole files**: the 4 MiB `read()` loop into BLAKE2b runs at 780 MB/s. `hashlib.file_digest` (466 MB/s) and `readinto` into a reused buffer (632 MB/s) were both slower on a 300 MB file.
- **JPEG decode at reduced size (`-lowres`)** for image fingerprints flips 2–4 hash bits even at level 1, so it was rejected: cached and new fingerprints must stay comparable.
- **Several images per ffmpeg run** saved under 5% CPU for 3.5–7x the memory.
- **Sound in the keyframe run.** With `--cropped-clips`, a video's sound timeline is read by its own ffmpeg. Reading it in the keyframe run's ffmpeg took 0.64 s against 0.56 + 0.15 s on a 120 s video, with the same CPU (1.1 s against 1.0 s). It saves one read of the file only, and the run fails outright on a file without sound unless that is known first.
- **All of a pair's exact-time offsets in one ffmpeg run** (`samples/`, cold): 5.3 s against 6.6 s for the clip checks, within run-to-run noise. A run with 12–26 inputs takes 1–2 s, as long as the separate runs: each input still decodes from the keyframe before its time, and that decode, not the process start, is the cost.
- **One decode for short videos**: the keyframes of a video under 15 s cost 0.06–0.10 s CPU beside 0.12–0.92 s for its 12 sampled frames (4 short samples: 0.31 s against 1.6 s). Taking both from one full decode saves about one ffmpeg start per short video, and the 12 frames would have to come out bit-identical to the cached ones.
- **Hardware decoding** (`-hwaccel videotoolbox`, 16 videos at once, 1080p): the keyframe read took the same time (6.4 s against 6.5 s, two thirds of the CPU), the 12 frames 11x longer (152 s against 13.5 s) and a full read 2x longer, and hashes moved by up to 12 bits, so cached and new fingerprints would no longer compare. Rejected.
- **Skipping non-reference frames in a full read** (`-skip_frame noref`, 16 sparse 1080p videos at once): 26 s against 47 s with identical hashes, but codecs differ in which frame is then picked (up to 2 s later), and the mirrored one-keyframe test clip (`k3`) was placed 1.08 s off. Rejected.
- **Short clips** (88 of 8–60 s, `--clips --cropped-clips`): the 12 frames are 83% of the reading time, keyframes 6%, sound 3%. The 12-frame read already costs about one decode of the video (25–30 s at 1080p: 2.9–3.2 s against 3.1–3.8 s for the whole file), and one worker per core is fastest (8: 40 s, 12: 36 s, 16: 32 s, 24: 33 s).
- **Exact-time seeks are decode, not start-up**: on the repo's files the step's ffmpeg CPU equals the sum of its runs' wall time (358 s each, 883 runs), about 0.3 s per seek at 720p with 10 s GOPs. `-probesize 32 -analyzeduration 0` saved under 2% with the same frames; `-noaccurate_seek` cut CPU 4.5x but returns the keyframe, not the frame at the time asked for. Neither is used.
- **ffmpeg is started with `posix_spawn`, not fork** (`runtime._run()`: a full path and `close_fds=False`): forking the big scanner process took about 21 ms per start while holding Python's lock, so every other thread waited.
- **Thumbnails** (Quick Look, at most 4 at once): one thumbnail takes 0.2–0.4 s, about the same as `sips` or `ffmpeg`. A run of 64 thumbnails at 4, 8 and 16 at once didn't finish in 10 minutes, so concurrency is untested and unchanged.

## Caches

Two rules:

- **Cache as much as possible.** Every step that reads file contents or runs ffmpeg is cached, down to single decoded frames, so a second scan of an unchanged folder reads almost nothing, and a step that was cancelled, failed, or asks again for something already read gets it from the cache. Per-file results are dropped the moment the file changes. What stays uncached is listed below, with why.
- **Clean per file once a group is done.** When the Trash step leaves a group with a single copy, every per-file cache forgets the trashed files and every answer another file holds about them (a clip check on the kept copy names the video it was checked against). The copy left keeps its own results, which the next scan reuses. A new per-file cache is added to `PER_FILE_CACHES` in `aftertrash.py` (docs/architecture.md, "After the Trash").

| Step                                               | Cache                                        | Key                                                                                                                                    | Measured                                                                                                                             |
| -------------------------------------------------- | -------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------ |
| Video and image fingerprints, clip keyframes       | `videos.marshal`                             | size, mtime, inode, ctime (`ctime` in each entry; entries from before it are given theirs once, as they are)                           | see the table below; a cached video without `off` is checked once: MP4-family header read in ~0.4 ms (`leadin.py`), else one ffprobe |
| Head + tail hash (stage 2), full hash (stage 3)    | `hashes.marshal` (`filecache.py`)            | size, mtime, ctime, inode                                                                                                              | 3 x 300 MB: 0.90 s cold, 0.18 s warm                                                                                                 |
| Byte-for-byte compare (stage 4)                    | `hashes.marshal`: each proven-identical set  | the same, for every member                                                                                                             | a new copy is compared with one known member, not the whole set                                                                      |
| Damage check                                       | `verified.marshal` (`filecache.py`)          | size, mtime, ctime, inode; `--deep-damage-check` verdicts in a field of their own                                                      | a rescan reads none of the files it checked                                                                                          |
| Frames decoded at exact times, and merge joins     | `framehashes.marshal` (`filecache.py`)       | the video's state; the field is the time and the crop (a merge join: the span); the value is the frames' hashes                        | the clip test set with its answers dropped: 4.9 s (35.7 s CPU) decoding again, 0.5 s from cached frames; 6.7 KB                      |
| Clips placed by sound, judged at every crop window | `soundchecks.marshal` (`filecache.py`)       | the clip's state; the long video's path, state and offset in the field; the value is `[offset, distance, mirrored, cropped]` or `null` | the off-centre test set: 41.6 s cold, 0.3 s rescan                                                                                   |
| Clips judged at exact times                        | `clipchecks.marshal` (`filecache.py`)        | the clip's state; the long video's path, state, offset and mirroring in the field; the value is `[distance, crop margin]` or `null`    | the clip test set: 6.7 s cold, 0.2 s rescan (`tools/verify_clips.py`)                                                                |
| Clips read in full, placed to the frame            | `clipchecks.marshal`: fields starting `at\|` | the clip's state; the long video's path, state, rough offset and mirroring; the value is the offset or `null`                          | the few-keyframe test set: 2.9 s cold, cached after                                                                                  |
| Clip vote (finding clips and partial overlaps)     | `clipvotes.marshal` (`scancache.py`)         | one digest of every video's path, keyframes and length in scan order, the clip settings and the matching code; the 4 newest kept       | 2,920 synthetic videos: 3.9 s voted, 0.2 s rescan                                                                                    |
| Similar-video matching                             | `videomatches.marshal` (`scancache.py`)      | one digest of every video's fingerprint in length order, the distance setting and the matching code; the 4 newest kept                 | `samples/`: written once, read back on the rescan                                                                                    |
| Similar-image matching                             | `imagematches.marshal` (`scancache.py`)      | one digest of every image hash in order, the distance setting and the matching code; the 4 newest kept                                 | `samples/`: written once, read back on the rescan                                                                                    |
| Merge: each part's facts (size, colour, sound)     | `mergefacts.marshal` (`filecache.py`)        | the part's state; the field is a digest of `merge.py`, so a fact added later is never missing from an old answer                       | a preview and its merge probe each part once                                                                                         |
| Thumbnails                                         | Quick Look PNGs in `$TMPDIR/dedupe-thumbs`   | path, size, mtime, ctime                                                                                                               |                                                                                                                                      |

All of them live beside `$DEDUPE_CACHE` (default `~/.cache/dedupe/`). Saves merge into the file under a lock, so two scans at once keep each other's results, and a Cancel keeps what finished. Every cache is also saved every 30 s while its step runs (`filecache.CACHE_EVERY`): a scan killed outright (the app's SIGKILL after 15 s, a crash, a power cut) resumes from there. Before, `filecache.py` caches were written only when their step ended, and a long clip check cancelled at 10% started again from 0.

- **Sound timelines** (`snd` in `videos.marshal`) are read only with `--cropped-clips`. Turning the option on later reads only sound, about 0.14 s per 120 s video, not the keyframes again.
- **`clipchecks.marshal`**: a field ends with the number of crop margins tried, so an answer from a scan without `--cropped-clips` is never taken for one with it.
- **With the option off**, the clip step on 500 synthetic videos takes 1.35 s instead of 1.9 s.

Not cached, and why:

- **Listing the folders**: it is what finds new and changed files.
- **Whole-library results across a change** (the clip vote, video and image matching): one added, changed or removed file, or a changed setting, runs the step again over everything. The grouping that uses the results (`lead()`) always runs: it asks the damage check, which has its own cache.
- **The clip vote across a change**: a video's result depends on every other video (a hash bucket shared by more than `BUCKET_CAP` keyframes is ignored, and which ones are depends on the whole library), so one added or changed video votes everything again. Reusing per-video results across a change could miss clips or find wrong ones.
- **Merging** (`--merge`): an action, not a check; each run writes a new file. Only the encode is never cached: the frames read to line up each join are (`framehashes.marshal`). Measured (16-core Mac): three 640x360 parts into 110 s in 12 s; three parts up to 1280x720 into 90 s in 40 s. A merge that stays HDR encodes HEVC 10-bit: two 1280x720 HLG parts into 55 s took 52 s, against 50 s for an H.264 merge of an HLG part beside an SDR one (before such a merge stayed HDR), both under load from other runs, so the ratio is not settled. Every merge with an HDR or 10-bit part now encodes HEVC. Every part is first checked for damage frame by frame (cached, see docs/scanner.md "Damaged parts").
- **The Trash step's re-verify** (`--delete`): it always re-reads every file. A similar group's kept file is also looked up in the damage cache: a hit costs nothing; a miss (the file changed, or the cache was cleared) reads every frame of it, about 30x a keyframe read. A cache there could let a changed file be trashed, which breaks rule 2. Afterwards it drops the trashed files, and only them, from every per-file cache (docs/architecture.md, "After the Trash").

ctime is in the key because it moves on every write and no tool can set it back. A file edited in place with its mtime restored (`touch -r`) is still read again; this was tested.

## The fingerprint cache file

`videos.marshal` (path: `$DEDUPE_CACHE`, default `~/.cache/dedupe/videos.marshal`) holds `{"version": 3, "frames": 12, "entries": {abs path: {"sig", "fp", "kf", ...}}}`. `load_cache()`, `save_cache()` and `prune_cache()` in `dedupe.py` own it; the file reads and writes go through `filecache.read()` / `filecache.write()`.

```mermaid
flowchart LR
  fa[fingerprint_all] --> lc[load_cache] --> rc[filecache.read_or_convert]
  rc --> fr[filecache.read]
  rc -- no file, videos.json beside it --> fw[filecache.write]
  fa --> sc[save_cache] -- file changed by another scan --> fr
  sc --> fw
  lc & sc --> eo[_entries_of: version and settings check]
```

Decisions:

- **marshal, not JSON or pickle.** Measured on a 145k-entry, 201 MB synthetic cache built from real sample entries (median of 3, fresh processes):

  | Format          | Load, GC on | Load, GC off | Save  | Size   |
  | --------------- | ----------- | ------------ | ----- | ------ |
  | JSON            | 8.5–10.8 s  | 3.3 s        | 3.1 s | 201 MB |
  | pickle (prot 5) | 2.1 s       | 1.4 s        | 1.6 s | 117 MB |
  | marshal (v4)    | 1.6 s       | 1.1 s        | 0.4 s | 147 MB |

  pickle would load a little slower and save 4x slower, and loading a pickle can run code; marshal only builds plain values.

- **Format version 4 is pinned** (`filecache.MARSHAL_VERSION`). Every Python 3.4+ reads it, so the app switching Python (macOS 3.9, python.org, Homebrew) keeps the cache. An unreadable file is a lost cache, which means hours of reading the library again.
- **Garbage collector off while loading.** The collector re-scans every container built so far as millions are made; off, the same load is about a third faster (JSON: 3x).
- **Tuples are stored as lists** (`filecache.plain()` on each new entry). JSON turned `fp["bars"]` (a tuple) into a list; marshal would keep it, and a tuple never `==` a list.
- **Unreadable means empty.** A truncated, foreign or other-version file loads as `{}` (everything is fingerprinted again) and the next save replaces it. Nothing raises into the scan.
- **The per-file caches use the same format and migration.** `FileCache` (`hashes.marshal`, `verified.marshal`) reads through `read_or_convert()` (converting `hashes.json` / `verified.json` once) and writes through `write()`. On 150k synthetic hash entries (31 MB as JSON, 27 MB as marshal), median of 3: load 0.30 s → 0.15 s, a save of 50 changes 0.73 s → 0.28 s.
- **Not loaded lazily.** A whole-library scan looks up every entry, so decoding each on first use would spend the same second, only spread out; a save would also have to tell decoded entries from raw ones.
- **Migration, once.** When `videos.marshal` is missing and `videos.json` (the JSON the scanner wrote before) is beside it, `filecache.read_or_convert()` converts it under the lock: the same content, marshalled, then `videos.json` and its lock are removed. A JSON that can't be parsed is removed and the scan starts empty; one of another version is converted and then reads as empty; one that can't be opened (permissions) is left and the scan starts empty. Of two scans starting at once, the second waits on the lock and reads the converted file. No code reads the JSON as a cache: it is only ever converted.

## Measured (16-core Mac, real cache unless noted)

| Stage                              | Original                          | Now                                               | Data                                                      |
| ---------------------------------- | --------------------------------- | ------------------------------------------------- | --------------------------------------------------------- |
| Matching similar videos            | 67.8 s                            | 3.6 s                                             | all 26,943 videos                                         |
| Voting for clips                   | 18.2 s                            | 1.3 s                                             | 3,000-video slice                                         |
| Matching similar images            | 11.2 s                            | 4.3 s                                             | all 51,203 images                                         |
| One cache save                     | 17.5 s; JSON at its fastest 5.0 s | 1.3 s; 2.8 s when another scan wrote it meanwhile | 145k synthetic entries, 201 MB as JSON, 147 MB as marshal |
| Cache load                         | 4.1 s (JSON)                      | 1.6 s                                             | the same                                                  |
| Cancel                             | 11 s; a second click hung         | 0.3–2.5 s                                         | mid-scan                                                  |
| ffprobe runs per video (`--clips`) | 3, 4.0 s CPU                      | 1, 1.5 s CPU                                      | the 25 sample videos                                      |
| Decoding the 12 frames             | 44.1 s CPU; 200 s CPU             | 27.7 s; 159 s                                     | 25 sample videos; 40 generated 1080p videos (16 long-GOP) |

The real-cache figures above predate the matching work below, which was measured on the synthetic set (`tools/synth.py`, 16 cores, `tools/bench.py` against the code before it, same result: yes). Re-measure on a real cache when one is at hand.

| Stage                                                       | Before | After  | Data                                                      |
| ----------------------------------------------------------- | ------ | ------ | --------------------------------------------------------- |
| Matching similar videos                                     | 1.9 s  | 0.8 s  | 20,000 videos                                             |
| Voting for clips and partial overlaps                       | 37.9 s | 11.3 s | 20,000 videos, 1.8M keyframes                             |
| Voting for clips and partial overlaps, 1 job                | 5.7 s  | 1.8 s  | 6,000-video slice                                         |
| Voting for clips: offsets for the exact-time check          | 57.3 s | 5.7 s  | 60 videos of 19,020 (cropped clips on: 187.6 s → 133.2 s) |
| Voting for clips with cropped clips on: the zoomed-in votes | 30.0 s | 4.0 s  | 20 videos of 19,020                                       |
| Matching similar images                                     | 1.6 s  | 0.6 s  | 40,000 images                                             |

## Cancel

The app runs the scanner in its own process group and sends SIGINT to the whole group, so workers and `ffmpeg` stop too. The scanner ignores further SIGINTs while it saves the cache and exits. The app sends SIGKILL if the scanner is still running after 15 s. Quitting the app (Cmd+Q, the Quit menu, closing the window) stops a running scan the same way and quits once the scanner has exited; before, Cmd+Q skipped it and the scan went on with no window. Each pool worker also waits on its parent (`_exit_with_parent()` in `runtime.py`) and exits when the scanner is gone, so a killed or crashed scanner no longer leaves its workers idle for good. The cache file is written to a temp file and renamed, so a kill can't corrupt it. A Cancel during the cache load (one C call, ~1.5 s) takes effect when the load ends. A Cancel during a clip pass (`_each()` in `clips.py`) drops the checks not yet started: its thread pool used to wait for the whole queue (200,000 checks on a large library), so the cache save after it never ran before the SIGKILL. A write that fails (a full disk) removes its temp file and leaves the old cache whole.
