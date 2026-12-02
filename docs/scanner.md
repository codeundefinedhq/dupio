# Scanner

> How the scanner matches files, its options, and the confidence score

## Byte-for-byte (every file type)

Cheapest filter first: **size** (metadata) → **head+tail** (64 KiB each end) → **full hash** (BLAKE2b) → **byte compare** of every reported group (skipped by `--fast`). False positives are impossible here.

## Videos (needs ffmpeg)

- **Picture**: 12 frames sampled evenly, black bars cropped, each turned into a 64-bit perceptual hash (DCT, like pHash) plus the hash of its mirror image.
- **Where sampling starts** (`lead_in()`): after the lead-in, the seconds before the first keyframe. A recording joined mid-stream (a TV or IPTV .ts) carries frames there that can't be shown. A stream copy keeps them, a re-encode drops them, so sampling from the file's start would compare different moments. Measured on a sample: the lead-in is 1.094 s in the .ts, 1.094 s in its stream copy and 1.08 s in its re-encode. An ordinary file starts on a keyframe (lead-in 0), so its samples are unchanged.
- **Seeking in stream formats** (.ts, .mts, .m2ts, .mpg, .vob: `verify.STREAM`): a seek can land past the time asked for, and the picture then waits for the next keyframe, up to a GOP late. `frames_at()` seeks 10 s early (`STREAM_PREROLL`, longer than a broadcast GOP of 0.5–5 s) and cuts to the exact time by timestamp. Before this, a .ts never matched even its own stream copy; now the three files above match at diff 0.0 and 0.8 with sound 1.00.
- **Cached fingerprints from before this** have no `off` field. On the next scan each such video's lead-in is measured once ("Checking cached videos"). For MP4, MOV, M4V and 3GP, `leadin.py` reads it from the file's header (`moov`: edit lists, first keyframe, composition offset) in about 0.4 ms with no process. Anything the header path doesn't model falls back to one ffprobe (about 50–80 ms): fragmented files, several picture tracks, no edit list with a composition offset, or a first sample that isn't a keyframe. Stream formats are re-read without a check. The header path matched ffprobe on all 52 test files it handled. For 27k videos the check takes about 10 s, down from about 160 s with two ffprobes per video. Only stream-format files and files with a lead-in are read again; the rest gain `off: 0`.
- **Sound**: the loudness envelope around the same points.
- **Match**: lengths agree (about 3%), at least 80% of frame pairs are within `--video-distance` bits (default 12) in one orientation, and the soundtracks don't disagree (correlation ≥ 0.9 when both have sound). Near-still videos must match within 4 bits.
- **Speed**: pairs are compared over forked processes, one per core (sets of 2,000+ videos). `vidmatch.py` (numpy) drops the pairs whose frames fail, for a batch of videos and every candidate of each at once; the few left get the full check, so sound and still-picture rules apply as written.
- **Keeper** (`quality()`): resolution, then length, then bitrate adjusted for codec (bitrates within 1.5x count as equal), then the older file, then a name without a copy marker, then the more natural name.

### Look-alikes (tested, matcher unchanged)

Files that look alike but are different were generated and scanned (see docs/testing.md for how):

| Look-alike pair                                                   | Result                                                                                       |
| ----------------------------------------------------------------- | -------------------------------------------------------------------------------------------- |
| Two tripod takes of the same room, the subject moving differently | not grouped: 8 of 12 frames close, under the 80% rule                                        |
| Two episodes sharing a 10 s intro and 5 s outro                   | not grouped                                                                                  |
| Two slideshows on the same template                               | not grouped (near-still: the 4-bit limit applies)                                            |
| Two screen recordings of one app, scrolling independently         | not grouped (3 pairs)                                                                        |
| Burst photos, the subject moved                                   | not grouped (16 bits apart); a camera nudge of 1.5% groups (4 bits), which is the same photo |

Heavy edits of one video sit close to the limit (10% crop: diff 10.0; a watermark: 9.5), so the limit can't be tightened without losing them. These ideas were tried for telling a same-layout, different-content pair from a heavy edit, using only stored fingerprints or one extra read, and none separated them:

- **Which bits flip between consecutive frames**: crop 0.46 and watermark 0.48 against a false pair's 0.57.
- **A 256-bit hash of the same frames**: watermark 0.17 against the false pair's 0.18.
- **Each video's frames minus its median frame** (only what moves): that false pair turned out to scroll identically (correlation 0.99). The test, not the matcher, was at fault.

Change the matcher only once a real failing pair is in hand, and add it to `tools/make-samples.sh`.

## Images

One picture hash, no bar crop, within `--image-distance` (default 6, max 7) and near-equal aspect ratio. Images under 32 px a side are skipped. Identical sets are settled by the byte step first; only one copy of each goes on to the similar step.

## Clips (`--clips`)

Finds a video cut out of a clearly longer one, using keyframes with timestamps.

- The long video must be at least `CLIP_EXTRA` (0.5 s) longer; clips under 6 s (`CLIP_MIN`) are not looked for. This also finds trimmed copies, even ones within the similar step's 3% length window. That step samples at fixed positions, so a 1.5 s trim of a 60 s video shifts every sample and fails there. A trimmed copy shows as a clip (`clip at 0:02-1:00`).
- Each clip is checked picture by picture at its offset, and rejected if it would also fit a clip-length away (footage too uniform to place).
- **The exact-time check** (`exact_clip_checks()`, `_exact_distance()`, `frames_near()`). The keyframe check compares each clip keyframe with the long video's keyframes up to `CLIP_TOLERANCE` (5 s) away. That only works where both files have a keyframe at the same moment, usually a scene cut. A clip cut mid-scene, or encoded with other keyframes, fails it even when it is a plain copy. Such candidates (2 votes are enough to look; the 8 most-voted videos per clip, `HOMES_TRIED`, keyframe-verified ones included) are judged on the long video decoded at exactly the clip's keyframe times, one frame either side, with up to 6 keyframes, at least 3 and 80% within the distance. At least 80% of the clip's keyframes must fall inside the long video, as in the keyframe check: a clip hanging off its end could pass on the few left over (8 s of a 30 s clip did). The keyframes chosen are those whose decode (from one frame early) starts just after a keyframe of the long video, so each seek decodes almost nothing; measured from the time itself, a keyframe up to 0.05 s past one of the long video's started before it and decoded the whole GOP before (2.4 s CPU instead of 0.4 s on a 720p video with 6 s GOPs). Decoding starts with the cheapest few that alone can fail the test at every margin (2 of 6, 1 of 3); most candidates are wrong and stop there without decoding the costly rest. How the frames are decoded, by long video in rounds, is under "Exact-time check: decoding by long video" below. All crop margins are hashed from one running-sum image (`picturehash.window_hashes()`), not once per margin. On the clip test set that took the step from 10.6 s to 6.7 s and ffmpeg CPU from 60 s to 36 s, every answer the same. Checking a pair's offsets in parallel on idle cores was tried and lost: 52 checks instead of 31, and it took cores from the slowest pair. Offsets tried: the voted ones, then ones that line one clip keyframe up with a nearby keyframe, up to 4. They run in order of how many clip keyframes land on a matching keyframe of the long video, so the right offset usually comes first; a match within 2 bits ends the search, otherwise the closest match wins. The far test (does it also fit a clip-length away) runs only on a match that could still win. A thin vote never passes on keyframes alone: the loose keyframe check needs the full vote (3, or 20% of the clip's keyframes). Before the cap counted exact-time candidates, every video with 2 stray votes was decoded: 13 million pairs on a large library, and the step looked stuck; on 300 synthetic videos the cap takes the pairs from 170,675 to 2,143 with the same keyframe matches.
- **Measured** on a 120 s video of 6 s scenes with 9 clips cut the way they come (mid-scene, small with sparse keyframes, dense keyframes, mirrored, letterboxed, colour-shifted, cropped, 9 s long, cut from a mirrored copy): 9 of 9 found (3 before the exact-time check, 8 before cropped clips). The first `--clips` scan of that set takes about 23 s; results are cached per pair of file states (`clipchecks.marshal`), and a rescan takes 0.2 s.
- A clip goes with a video it is a plain copy of before one it is sharper than (`place()` in `clips.py`), then with the longest video it was found in that is being kept. Without the first rule a longer, blurrier video holding the same footage took the clip as "both kept", so a plain copy of a sharp video was never offered (`clipset-twohomes`). Copies the similar step removes are searched as long videos too, never as clips: a clip found only inside a removed copy (cut from a re-upload, say) belongs to that copy's keeper, with its mirroring corrected. A removed copy is decoded only for clips its keeper does not already hold, and a keeper is never taken as a clip of itself (a keeper trimmed shorter than the copy it replaces).
- A clip that is the better copy of its part is **sharper** (`better_clip()`): more than 1.1x the long video's pixels, or the same picture size at over 1.5x its codec-adjusted bitrate (within 1.5x is encoder noise, as in `quality()`). It is listed in a `hold` group and nothing is suggested for removal.
- Speed: clips are searched over forked processes, one per core (2,000+ videos), which share one index instead of copying it. `clipvote.py` (numpy) holds the index as flat arrays, each bucket sorted longest video first, and casts each clip's votes in bulk.
- **Clips read in full.** A video whose keyframes are on average more than `2 x CLIP_TOLERANCE` (10 s) apart is read in full: one picture every 2 s (`FULL_STEP`) instead of its keyframes. So is a video of 6 s or more with fewer than 3 keyframes (`CLIP_EXACT_MIN`), however short. Before that rule, such a clip was never checked by its pictures, and a silent one was never found: an 8 s clip with one keyframe, or 15 s with two (x264 puts one every 10 s). The pictures are picked with `select`, not `fps=`. Each `fps=` tick takes the last frame before the next tick, so at 1/2 fps every picture was labelled 0.96 s early. Timelines read that way (no `kf_pts` in the cache) are read again.
- **Placed to the frame** (`sharpen_clip_offsets()`, `_sharpened()`). A clip read in full has a picture only every 2 s, so a scene cut between two of them can sit anywhere in that gap. Keyframes alone placed the test clips up to 3 s off. Every frame of the clip's first 20 s (`SHARPEN_SPAN`) is matched against every frame of the long video within `CLIP_TOLERANCE` of the rough offset. The offset with the fewest misses wins, then the lowest mean distance: in a slow scene a wrong offset matched all but the frame across the cut, with a better mean than the right one. This decodes about 30 s of each video per clip, on the cores left idle, and is cached in `clipchecks.marshal`. Within one scan each decode (the clip's 20 s, a window of the long video) runs once however many pairs need it: a clip with several candidate homes was decoded once per home, and on the repo's test files ffmpeg CPU for this pass fell from 524 s to 250 s. Cropped matches keep their own placement, and .ts files their rough one (their seeks land late).
- Limit: a clip that shares no keyframe moment with the long video and whose pictures differ by more than the voting bands allow gets no votes, so the pictures never check it. It can still be placed by sound (below). Trimmed copies are found only with `--clips` ("Find clips" in the app).

### Exact-time check: decoding by long video

```mermaid
flowchart TD
  E[exact_clip_checks] --> J1["_judge(): candidates without a cached answer"]
  J1 --> R1["round 1, 'Clip checks: first frames':<br/>the cheapest keyframes of every candidate"]
  R1 --> R2["round 2, 'Clip checks: closer look':<br/>the rest, for candidates still in"]
  R2 --> J2["_judge(): the far test of every match,<br/>'Clip checks: repeated footage'"]
  J2 --> P["pair(): pick each clip's offset from the answers"]
  R1 & R2 & J2 --> D["_decode_each(): by long video, longest first"]
  D --> S["exactframes.seek_runs(): times that share a keyframe, one seek"]
  S --> F["exactframes.frames_by_runs(): ffmpeg, up to 4 seeks a run"]
```

- **Where it lives**: `exact_clip_checks()`, `_judge()`, `_decode_each()`, `_score()` and `_best()` in `clips.py`; `seek_runs()`, `frames_by_runs()` and `frames_near()` in `exactframes.py`.
- **By long video, not by pair.** Each round gathers the times every candidate needs in each long video and decodes them together, so copies of one clip (which ask the same video at the same times) and candidates whose times sit between the same two keyframes share one decode. Checked pair by pair, 63% of the seeks on the repo's files decoded a frame another check had already decoded.
- **One seek for times between the same keyframes.** A seek decodes from the keyframe before its time. Times with no keyframe between them (from the MP4 header, `leadin.mp4_keyframes()`, with 0.1 s to spare since header times are a frame off) are decoded from one seek: the picture is scaled to 64x64, split, and each branch trimmed at its own time, as a seek of its own would cut it. ffmpeg stops once every branch has its three frames; a trim at the run's end could cut a video under 3 fps short.
- **Same frames as one seek per time**, checked on 377 videos (every format in `samples/` and `scratch/`, damaged ones included): every frame byte-identical. Not for stream formats (.ts and the rest of `verify.STREAM`) or formats with no header keyframes: a broken .ts recording (`scratch/fmt/rec.ts`) gave other frames decoded on than seeked to, repeatably, so those keep one seek per time.
- **A failed run** (an ffmpeg error, or frames missing) is retried one time per ffmpeg, so one bad seek fails no other time. Retrying a whole run at once let one damaged file's bad seek fail the rest.
- **4 seeks per ffmpeg** (`RUNS_PER_FFMPEG`): at 24, runs of up to 60 s kept a few cores busy alone at the end of each round (repo folder: 307 s against 236 s at 4).
- **Each frame hashed once per long video** (`_hash_trios()`), for every margin, before any candidate is scored: copies of a clip ask for the same frames, and hashing them per candidate was most of the step's Python time.
- **Rounds give the same answers as checking one pair at a time.** Round 1 decodes the keyframes that alone can fail every margin (`_exact_keys()`); round 2 decodes the rest only for candidates still in. The far test is decoded for every match, a superset of what `pair()` reaches (matches are a few % of candidates). `pair()` then works from the answers alone, in the same order with the same early stop. `_exact_distance()` is the one-pair version, used only when an answer can't be stored (a file whose state can't be read).
- **Cached** as each long video finishes (`clipchecks.marshal`, saved every 30 s): a Cancel or a kill keeps every answer worked out.
- **Frames cached too** (`framehashes.marshal`, `_decode_each()`): each decoded time's hashes, per long video state and crop (`_frame_fields()`), saved as each ffmpeg part ends. An answer is lost when the clip changes, a Cancel lands before its long video finishes, or a new clip asks the same times; the frames then come from the cache, not ffmpeg. A frame ffmpeg failed to give is never cached, so it is decoded again next scan.
- **Measured** on the repo folder (1,354 files with a generated set of 6 long videos and 720 clips and copies, `--clips --cropped-clips`, from cached fingerprints, against the step as it was checked pair by pair): the exact-time step 654 s to 342 s, its ffmpeg CPU 8,069 s to 4,035 s, the whole scan 812 s to 463 s; all 389 groups the same, in the same order. 4 seeks per run, hashing once per video and starting ffmpeg with `posix_spawn` then halved the step's Python CPU (120 s to 56 s), with the same groups; its wall time was within the noise of a loaded Mac.

### Cropped clips

A clip cropped evenly (edges cut off, then scaled back up) is found, up to about a 30% crop, and marked `cropped`. The app never auto-ticks it: the crop may be the point of the copy.

All of it runs only with `--cropped-clips`: without it, no zoomed-in index is built, the exact-time check tries the whole frame only, and no sound is read. An exact-time answer is cached with the number of margins tried, so a whole-frame "no" is never reused as a cropped one.

**Where it lives**: `picturehash.py` computes the hash of a frame and of the frame zoomed in (`inset()`, `ZOOMS`). `keyframes()` in `media.py` stores the zoomed hashes with each keyframe, and `clip_index()` builds a second `clipvote.ClipIndex` over them. `_clip_finds()` votes against both. `_exact_distance()` picks the crop margin.

```mermaid
flowchart LR
  K["keyframes(): hash + mirror + 5 zoomed hashes"] --> I1["ClipIndex: pictures"]
  K --> I2["ClipIndex slots 2-6: zoomed pictures"]
  C[clip's picture hashes] --> I1 & I2
  I1 -- full vote --> V[keyframe check]
  I1 -- thin vote --> E
  V -- fails --> E["exact-time check: margins 0-11, one for the whole clip"]
  I2 -- any vote --> E
  E --> R["clip, cropped = margin > 0"]
```

Decisions:

- **Zoom the long video, not the clip.** A crop is the long video zoomed in, and a clip can't be zoomed out: its edges are gone. So the index holds each keyframe zoomed in by 2, 4, 6, 8 and 10 of 64 px a side (6%, 12%, 19%, 25%, 31% of the picture), and the clip probes it with its plain hashes, mirrored too. The zoomed hashes are not mirrored: the zoom is centred, so the clip's mirror hash still matches.
- **Why a ladder of 2 px**: a 10% crop is 10–14 bits from the uncropped frame, past what one 16-bit band survives. 1 px (1.6% a side) off the right zoom costs 2–6 bits, and 3 px costs 6–16. Rungs 2 px apart are never more than 1 px off for crops from about 3% to 34%. A 30% crop is 2–8 bits from the 9–10 px zoom. Below that the plain index already matches.
- **Zoomed votes never pass on keyframes.** The keyframe check takes any keyframe within 5 s. Zooming footage (a Mandelbrot render in `samples/`) passed it uncropped against unrelated zooming footage. Zoomed votes go to the exact-time check only.
- **One margin for the whole clip.** The exact-time check tries margins 0–11 on the decoded frames (`picturehash.MARGINS`). Each margin must pass on its own, and the smallest margin within 1 bit of the best wins. Noise then can't call an uncut clip cropped; a 5% crop matches at margin 0 and is not marked.
- **Numpy hash**: `picturehash.hashes()` gives the same bits as the Python loop it replaced (1,484 frames, 4 crops) at 20x the speed. Each keyframe now costs four hashes, and the exact-time check needs 8 margins x 18 frames.
- **Cost**: a keyframe timeline cached without zoomed hashes is read again (`timeline_for()`), so the first `--clips` scan after this re-reads every video's keyframes. The zoomed index holds 5 entries per keyframe; its bucket cap scales with that (`BUCKET_CAP` x 5). On 500 synthetic videos the clip step took the same time with 5 zooms as with 3, with the same result.
- **Measured** (`scratch/cropedge`, cuts of the 120 s test video): 5%, 10% mirrored, 12% at a smaller size, 20% and 30% are found. A 10% crop from one corner, and a cropped 14 s clip whose encoder gave it only 2 keyframes, get no picture votes; with their sound they are placed by sound instead. Unrelated footage cropped 10% is not matched. In near-still footage the place can be off by up to a second (0:41 for 0:40).

### Clips placed by sound (`--cropped-clips`)

Only with `--cropped-clips` (the app's _Also find cropped clips_, off by default): it decodes both videos for every clip the pictures did not place, the slowest part of a clip scan (see "Slow passes are options" in docs/performance.md). Without it those clips are not found; nothing else changes. A clip the pictures place nowhere is looked for by its sound, then confirmed on its pictures at any crop size and position. This finds crops away from the centre (a corner, one side), crops to another shape (9:16 or 1:1 cut from 16:9), and clips with fewer than 3 keyframes, as long as the clip kept its sound. It is marked `cropped` when the matching window is not the whole frame.

**Where it lives**: `soundclip.py` reads each video's loudness timeline (`timeline()`, stored as `snd` with the keyframes), indexes it (`SoundIndex`), places a clip (`locate()`) and sharpens the offset (`refine()`). In `clips.py`, `sound_clip_homes()` runs it for clips with no picture home, and `_window_distance()` confirms each place with `picturehash.best_window()`.

```mermaid
flowchart LR
  P[picture votes and checks] -- no home --> S["SoundIndex.locate(): key votes, then timeline correlation ≥ 0.9"]
  S --> R["refine(): 100 Hz loudness, offset to ~10 ms"]
  R --> W["_window_distance(): clip and long video decoded at 6 even times"]
  W --> B["best_window(): every crop 42-64 px, every position, both orientations"]
  B -- 80% of frames within the distance, one window --> H[clip home, cropped if not the whole frame]
```

Decisions:

- **Sound finds the place; the picture decides.** A crop changes the picture but never the sound. Covering every crop position in the picture index would take about 285 hashes per keyframe (4 GB of index for the synthetic library); one loudness timeline is 10 bytes a second. Sound alone is never enough: the same song under other footage (`x1` in the test set) is placed by sound and rejected on the picture (its best frame is 18 bits off, against a limit of 12).
- **Keys are which way the loudness moves**: 16 comparisons of 0.3 s means, 4.8 s of sound. That survives re-encoding and volume changes. A step under 1 dB may go either way, so both are probed (keys with more than 2 such steps are skipped: silence, a hum). The index keeps every 2nd position to halve its memory. 4 votes at one offset (to 0.2 s) earn a correlation check of the whole timeline. Repeating sound (a chorus) gives several places; the picture check settles which one.
- **The clip's own frames, not its keyframes.** Both files are decoded at 6 evenly spaced times. An encoder can give a 14 s clip only 2 keyframes, and that clip would otherwise never be checked.
- **Thousands of windows, one running-sum image.** A search tries 4,324 windows (13,623 for a 9:16 crop). `picturehash.window_hashes()` builds each frame's running-sum image once and hashes every window from it in numpy batches; `hashes()` is the one-window case of the same code, so a window's hash is bit for bit a fingerprint's. The first ranking pass compares bits in numpy without making Python lists. The clip and the long video are decoded at the same time, the long one at all 6 moments (the moments the clip shows blank are dropped after). On the off-centre test set: 36.7 s → 8.6 s, every report field the same.
- **A partner as long as the clip counts too** (down to 0.5 s shorter): a whole video re-cut to 9:16 or square is a crop of all of it, which the similar step (whole frames, same shape) misses. It shows as a cropped clip from 0:00 to the end.
- **The shape a video plays at.** The window's shape uses the size each video is shown at, with rotation applied (`media.display_size()`, one ffprobe per video checked). A phone stores a vertical video wide; when ffprobe can't tell, the check fails safe.
- **A window has the clip's shape.** The clip's picture (inside its black bars) is width/height of its file; the window's width over height is that over the long video's (`_content_aspect()`). Within 5% (`IMAGE_ASPECT`) it counts as the same shape. A crop to another shape costs no wider search: only size and position vary. A phone video whose size is stored before rotation gives the wrong shape, and its check fails safe (not found).
- **One window for the whole clip**, as with centred crops. The first frame ranks all 5,525 windows (×2 orientations), and the best 60 are tried on every frame. About 1.4 s per place, cached per pair of file states (`soundchecks.marshal`).
- **Only clips nothing else placed** go through it, and at most 3 places each. A clip with no sound, or with its sound replaced (`x2`), is not found this way.
- **Measured** (`scratch/clipset-offcentre`, `tools/verify_clips.py`): 10% from a corner, 15% from the other corner, 20% off-centre at a smaller size, 10% at one side mirrored, 30% off-centre, 9:16 cut from 16:9 and a square cut off-centre are all found at their offsets. Both decoys are not matched. The first scan of that set takes 41.6 s; a rescan takes 0.3 s. Samples are unchanged. Reading sound costs 0.14 s for a 120 s video, against 0.64 s for its keyframes. The sound index has not been measured on a real library.

## Damaged files

A truncated or corrupted copy can still fingerprint like its original, since 12 frames rarely land on the damage. Without a check it could be the copy kept, because an older or same-size copy wins `quality()`.

**Where it lives**: `verify.py` reads one file (`damage()`), picks the read (`command()`) and caches verdicts (`check()`). `lead()` in `similar.py` is the leader clustering shared by similar videos and images; `find_clips()` does the same for the long video a clip is removed into.

```mermaid
flowchart LR
  A[all_matches / close images] --> L[lead: best copy claims its matches]
  L --> C{leaders not checked yet?}
  C -- yes --> V[verify.check: ffmpeg, parallel, cached]
  V -- some damaged --> R[damaged leaders rank last] --> L
  V -- all sound --> G[groups]
  C -- no --> G
```

Decisions:

- **Only would-be keepers are read**, never every file. A damaged removal is harmless, because the kept copy is the one that has to play. A damaged leader drops behind every sound copy and the claiming runs again. Each round checks only the new leaders, all at once. Most scans need one round.
- **A damaged copy is kept only when every copy checked is damaged.** The app then marks it Damaged instead of Recommended and ticks nothing in the group.
- **A clip is never removed into a damaged long video.** It stays unlisted unless a sound long video holds it.
- **Two reads, by codec and container**: H.264 and HEVC in MP4, MOV, 3GP, MKV, WebM or FLV store each NAL unit with its length. Every packet is parsed even when only keyframes are decoded (`-skip_frame nokey`), so their damage shows at about 10x the speed of a full decode. In .ts, .mpg or .avi they use start codes, and damage between keyframes leaves no trace in a keyframe-only read. Those files, and mpeg4, msmpeg4, mpeg2 and wmv (the AVI era), get a full decode at 1/8 size with IDCT skipped (`-lowres 3 -skip_idct all`), about 30% faster than a plain decode. Images get that same read.
- **ffmpeg stops at the first damage line** (the process is killed), so a broken file costs less than a sound one.
- **What counts as damage**: any error-level line, plus warning-level lines saying corrupt, truncated, partial file, EOI missing or ended prematurely (a cut AVI reports only `Packet corrupt`). Two exceptions, both for recordings, and both proven by position, not trusted by name. Start-of-stream messages (`JOINED`: missing PPS, missing references) are ignored until the second keyframe decodes; a TV or IPTV recording joined mid-stream prints them for its first GOP. In stream formats (`STREAM`: .ts, .mts, .m2ts, .mpg, .vob), an error before the second keyframe, or one with no two keyframes after it (the last GOP), makes the file **not proven sound** (`not proven sound, broken in its first or last seconds: …`), not damaged and not sound: a recording joined or stopped mid-stream breaks there, but so does damage there, and the read cannot tell them apart. It ranks behind sound copies like a damaged one, so a proven copy is kept first; when every copy is unproven, nothing is ticked. The app labels it "Not proven sound", not "Damaged". Before, those errors were ignored: a .ts blotted in its first or last 10 s read as sound, was kept over a sound copy, and the sound copy was auto-ticked. The cost: a sound recording joined mid-stream (`samples/Camera/match recording.ts`) now loses to a lower-resolution copy proven sound. An error after the first GOP with two keyframes after it is damage, as before. An MP4 cut short is damage too. A video that decodes no frame at all is not sound. ffmpeg's `showinfo` on keyframes gives those positions. It prints one `n:` line per frame plus colour and config lines, and only the `n:` lines count (`KEYFRAME`); counting every line let the broken frame confirm itself.
- **Cached** per file state (size, mtime, ctime, inode) in `verified.marshal`, through `filecache.py`. A later scan reads nothing for unchanged files, and a file edited in place is read again. Each file is decoded with one thread, and files are checked side by side, one process per core: with more decoder threads, H.264 reported a broken keyframe with no line at all (ffmpeg 8.1, 4 and 16 threads). With frame threads, H.264 reports a broken frame only as an info-level `concealing … errors` line, which also counts (`CONCEAL`). The biggest files are read first, so one long video doesn't finish alone at the end. A Cancel keeps the verdicts that finished. A check that runs past an hour is not proven sound and is not cached. The verdict is stored under a fingerprint of the check rules (`RULES`), so changing any rule re-checks every file.
- **The soundtrack is read too**: the first audio track is decoded in full beside the picture, and its errors count the same way (a soundtrack with 20 broken AAC packets: `Number of bands (69) exceeds limit (44)`). It costs little: 0.08 s against 0.06 s on a 20 s sample.
- **Every frame, as an option** (`--deep-damage-check`, the app's _Check every frame for damage_, off by default). The keyframe read misses damage in an H.264 or HEVC P- or B-frame that leaves packet sizes intact. A full decode (the 1/8-size read above) finds it: a sample with one P-frame overwritten reads as sound by keyframes and as `concealing 817 DC… errors in P frame` in full. It costs about 30x on those files (0.61 s against 18.3 s for a 2-minute 720p video), so it is the user's choice (see "Slow passes are options" in docs/performance.md). Its verdicts are cached under their own field. A file read in full in both modes (AVI, .ts, images) is stored as a full read, so a deep scan reuses it; before, every deep scan read those again. A full decode's verdict answers a keyframe check too, but a keyframe check's "sound" never answers a full one.
- **Not caught**: a broken packet in WMV/ASF, which the demuxer drops without a word (2 frames lost in a test), and, without `--deep-damage-check`, damage only in H.264/HEVC frames between keyframes.
- **Tested** (ffmpeg 8.1): sound H.264, HEVC, VP9/WebM, MPEG-4 (AVI, MKV), MPEG-2 TS, WMV, ProRes, JPEG, PNG, HEIC, GIF and TIFF all read as sound, and .ts recordings joined mid-stream or stopped mid-frame read as not proven sound (above). Blotted or cut copies of each are caught, except the blotted WMV above, and so is a mid-stream recording with damage mid-file. Lines from the output side (`[null @ …]`) never count: libx265's default encode (B-frames, keyframe every 250) made the null muxer complain about the keyframe-only output's timestamps, and every such HEVC file read as damaged, so a worse copy was kept. `python3 tools/verify_samples.py` checks every sample: `samples/Damaged/` and the recording joined mid-stream must be flagged and everything else sound.

Samples: `npm run samples` builds `samples/Damaged/` (cut and blotted MP4, AVI, JPEG, dated 2020 so `quality()` would prefer them, plus a pair where every copy is damaged).

## Partial Overlaps (`--clips`)

Videos that share a long stretch while neither holds the other: 0–60 s and 30–90 s cut from one 90 s recording. Before, neither step reported them, since they aren't the same length and neither is a clip of the other.

- **Where it lives**: `overlaps.py` (`of()`), run beside the clip search in the same forked workers. `_clip_finds()` in `clips.py` casts each video's votes once and hands the strong ones to both: voting twice made overlaps cost more than the clip search itself. `overlap_groups()` turns the pairs into groups.
- **How**: each video's keyframes vote for (other video, time offset) pairs, as for clips. For each strong offset, the shared stretch is worked out from both lengths, and the keyframes inside it must match (`MATCH`, 80%). Each pair is found once, from its lower index.
- **What counts**: at least 20 s shared (`MIN_SECONDS`) and at least half the shorter video (`MIN_SHARE`), so two episodes with the same 30 s intro don't qualify. Pairs where one holds the other are skipped, since the similar and clip steps report those. Footage that also fits half the stretch away is too uniform to place and is skipped, as with clips.
- **Chained** (`chains()`): pairs that share a video join one group, through any number of others. 0–60 s, 25–85 s and 50–110 s of one recording are one group although the first and last share only 10 s, too little to pair them directly. Each video is placed on one timeline by walking the links breadth first from the longest video and adding up the pair offsets; the earliest start is 0. A video reachable two ways is placed through the first link found: the offsets agree within the keyframe tolerance, so the other path adds nothing. `mirrored` is against the first video (flips along the path cancel out); `distance` is against the video it was linked through.
- **Reported as** a keep-all group (`hold` and `overlap`): the longest video first, the rest by start, each with `place` (`keep_place` for the first): its [start, end] on the timeline. Nothing in it is ever suggested for the Trash or auto-ticked, and "Tick all" leaves it alone. Videos already removed as clips are left out.

## Merging Videos That Share Footage (`--merge`)

A group of videos sharing footage can be joined into one new video: the app's **Merge** button on that group, or **Merge all (N)** in the footer for every such group in one run. The parts are never touched; the new file goes beside the group's first video as `<name> (merged).mp4` (numbered when taken), or into another folder (`--into N=FOLDER`, the dialog's "Saved in"). A folder that is missing or not writable fails that group with `cannot write into …` before anything is read (`FolderRefused`; the preview marks it `folder: true` so the app can fall back).

- **Where it lives**: `merge.py`. `merge_groups()` takes group numbers of a saved scan (`--merge PLAN.json --groups 2,5`, from 1); `merge_group()` checks, lines up, encodes and verifies one; `segments()` decides what plays when; `best_offset()` lines up two parts to the frame; `command()` builds the one ffmpeg run; `merged_groups()` writes the group as it reads afterwards; `preview_groups()` (`--preview`) says what each merge would make, nothing written.
- **Lining up the joins**: the scan places videos from keyframe votes, off by up to a keyframe gap. Each join sits inside the stretch the two parts share (see Segments), and every frame within 3 s of it (`ALIGN_SPAN`) is hashed in both parts; the offset within 5 s (`ALIGN_TOL`) of the scan's place with the fewest misses, then the lowest mean distance, wins, as in `_sharpened()` for clips. No offset matching 80% of the frames: the group is not merged. Tested: on cuts of one recording, every part sits in the merged video within one frame (0.04 s at 25 fps) of its true place. Limit: where the picture barely changes for a few seconds around a join, offsets up to 0.2 s apart score the same, and one can win: a slow zoom of a fractal joined 0.2 s late, so that much played twice. Hashing an HDR part's frames as SDR first scored the same, so it is not done.
- **Join frames cached** (`_cached_hashed()`, `framehashes.marshal`, field `span|start|seconds`): a merge tried again (cancelled, or its encode or checks failed) reads no join's frames twice. The demo group of three parts: 3.1 s to line up, 0.02 s from the cache, same segments. A read that gave no frames is never cached.
- **Segments: the best part plays** (`_runs()`, `_cuts()`, `quality()`): at each moment of the timeline the best part with footage there plays: a part not proven damaged first, then the most pixels, then HDR, then more bits (10 over 8), then a clearly higher frame rate (tiers 24–30, 48–60, 100+), then a clearly higher bitrate. The bitrate counts per pixel per second and only by tier (`tiers()`, `RATE_STEP` 1.5): copies of one encode differ by a few percent, and ranking by the bitrate itself moved every join off mid-way; a 3 Mb/s copy beside a 300 kb/s one is a tier up. A tie stays with the part already playing, then the earliest. A better part takes over 4 s (`JOIN_MARGIN`: `ALIGN_SPAN` + 1) inside the stretch both share, so its join has frames on both sides to line up; equal parts, or a shared stretch under 8 s, join mid-way. A better stretch too short to hold its two joins is dropped. So a 720p part inside a 360p recording plays for all but 4 s at each end, and the 360p plays around it. A part that never plays is placed by the scan's timeline.
- **Encoding**: always a full re-encode (H.264 CRF 18, or 10-bit HEVC: see below; AAC; `+faststart`, always `.mp4`): an exact-frame cut inside a stream needs one, and parts often differ in container, size, codec, rate or colour (a `.mov`, an `.mkv` and a `.webm` merge alike). Each segment is read with an accurate `-ss`/`-t` (no `-ss` for a segment from a part's start: in an FLV whose streams start a little after 0, `-ss 0` landed 1.5 s in, so the merged video lost its start and repeated a stretch at the join), deinterlaced when its part is (`bwdif`: the result is progressive), scaled to fit the largest part by its display shape (`facts()` applies the pixel aspect: a DVD's 720x576 at 64:45 plays 1024 wide; `reset_sar` keeps the scale from squashing it), set to the highest frame rate, flipped when mirrored, then all are concatenated. A part tagged with another matrix (BT.601 SD) or full range (MJPEG) is converted to BT.709 limited range and the result tagged so; before, the result took the first part's tags and every other part's stretch shifted colour. An untagged part is passed as it is: ffmpeg would read it as BT.601 and shift an HD one. A part with no sound gets silence for its segment when another part has sound. Sound is resampled to 48 kHz in the widest layout any part used has (stereo at 192k, 5.1 at 384k, 7.1 at 512k; a narrower or silent part is placed into it), so no part's surround is mixed down. Tags come from the first part: ffmpeg copies its place and camera but drops `creation_time` (set from `facts()`, or Photos would file the merged video under the day it was made), and the `.mp4` muxer drops an iPhone's `com.apple.quicktime.*` keys (place, make, model) unless `use_metadata_tags` is on (`MUX`).
- **The best of every part is kept** (`form()`, `_convert()`): the merged video has what the best part used has, never the least. HDR when any part is HDR: HLG when HLG and PQ parts mix (Apple devices play it natively), the other parts converted into it, an untagged SDR part taken as BT.709 from 720 lines and BT.601 below (what players assume). 10-bit HEVC (`libx265` CRF 20, `hvc1` tag for QuickTime and Photos) when a part is HDR or 10-bit, else H.264 8-bit. Before, mixing HDR and SDR made the result SDR, and an HDR stretch played washed out or lost its HDR. Converting between HDR and SDR needs the scale filter's colour management (its `intent` option, ffmpeg 8.1 tested). Without `libx265`, or without colour management where parts must be converted, the merged video falls back to 8-bit SDR, and each part records what it lost (`lost()`: HDR, 10-bit, surround); the app never ticks such a part. An ffmpeg that cannot convert an HDR part at all refuses the merge with the reason. SDR parts tagged with another matrix (BT.601) or full range are converted to BT.709 limited; an untagged SDR part going into SDR is passed as it is. The Merge dialog shows "HDR (HLG)", "10-bit" and "5.1 sound" on the merged video, and "HDR (HLG): converted to SDR" on a part that falls back.
- **Which way it faces**: the orientation most of the footage has, by length: one mirrored re-upload, even the longest part, does not flip the result.
- **Damaged parts** (`verify.check(deep=True)`, `_refuse_damaged()`): the scan never checks the parts of a group sharing footage (only would-be keepers), and a keyframe read misses damage in P- and B-frames. So before lining anything up, every frame of every part is checked (cached per file state in `verified.marshal`, the parts side by side: 2.6 s for a 40 s 640x360 H.264 part, 10 s for a 720p HEVC one, under load). A damaged part ranks last in Segments, so it plays only where no sound part has the footage; if it plays at all, the group is not merged and the reason names it. A damaged part the sound ones cover is left out and listed with its damage. Why not trust the merged file's own check: ffmpeg conceals a broken frame and the re-encode is clean, so before this fix a part blotted between keyframes merged into a file marked sound. The preview runs the same check (`_parts()`), so the Merge dialog already says "Cannot merge: … is damaged", or "damaged, left out" on a part the others cover, and the merge then reads the verdicts from the cache.
- **Checks before it counts**: every part must still match the plan's signature (size, mtime, inode); the merged length must be within 0.5 s and a frame of the segments' total; the merged file must pass the deep damage check (`verify.damage()`, every frame). Any failure: the half-written `.part.mp4` goes to the Trash (never unlinked), the group stays as it was, and the reason is reported. Cancel does the same for the merge in progress; merges already finished stay.
- **Preview first**: Merge and Merge all open a dialog before anything is encoded: per group, the output file, length, size, frame rate and sound, a bar of the merged video coloured by the part each stretch comes from, and every part with its place, the stretch of it used, and notes (flipped back, silent, scaled, not used). With several groups each has a tick. The preview runs `segments()` on the scan's places without lining up joins (0.4 s for two groups once the parts' damage verdicts are cached: one ffprobe per part; the first time, plus the damage check), so each cut may still move by a few frames when merging lines it up; a part changed since the scan shows as "Cannot merge" there already.
- **Afterwards**: the report and plan are saved after each merge (`save_pair()`), so they still line up group for group. The group becomes a `merged` keep-all group: the merged video to keep (badge Merged) and every part listed with `clip_at`, its exact place in it. Each part carries `lost` (`lost()`): what the merged video does not hold of it, such as HDR or surround sound the ffmpeg in use could not keep. The app ticks the parts with nothing lost for the Trash (docs/app.md); `--delete` re-checks each against the scan. A failed or cancelled merge trashes nothing.

```mermaid
sequenceDiagram
  participant A as app.ts
  participant M as main.ts
  participant P as dedupe.py --merge
  A->>M: mergePreview([group numbers])
  M->>P: --merge PLAN --preview --groups 2,5
  P-->>M: {"groups": [out, length, used, parts], "failed": [...]}
  M-->>A: the dialog; the user ticks groups and presses Merge
  A->>M: saveChoices, then merge([ticked group numbers])
  M->>P: --merge PLAN --groups 2,5
  loop each group
    P->>P: check signatures, facts(), segments() with best_offset() per join
    P->>P: one ffmpeg re-encode into .part.mp4, length and damage check
    P->>P: rename, merged_groups(), save_pair()
  end
  P-->>M: {"merged": [...], "failed": [...]}
  M->>M: read dedupe-report.json
  M-->>A: {report, missing, merged, failed, cancelled}
```

## Choosing What to Keep (exact groups)

- **Junk names**: if every other copy has a machine-made name (`TG - [ @X ] 2060`, hex, IMG/DSC noise), the one real name is kept (`auto_junk()` in `naming.py`).
- **Otherwise the naming rule** (`--same-folder`, the app's _Same-folder copies_): `e` the most English-like name without a copy marker (a family word such as mom or birthday counts in its favour), `n` the shortest, `o` the oldest. Nothing is asked: you change the choice by ticking in the app.

## Options

The options are the app's, one for one (_Options_ in the app → flag):

| Option                                                 | Default              | In the app                   | Effect                                                                                   |
| ------------------------------------------------------ | -------------------- | ---------------------------- | ---------------------------------------------------------------------------------------- |
| `--types`                                              | `video,image,other`  | Videos / Images, Other files | what to scan                                                                             |
| `--min-video-size` / `--min-image-size` / `--min-size` | 1 MB / 100 KB / 1 MB | Skip small files             | skip smaller files                                                                       |
| `--video-distance` / `--image-distance`                | 12 / 6               | Video / Image strictness     | how different pictures may be                                                            |
| `--same-folder`                                        | `e`                  | Same-folder copies           | which copy to keep (above)                                                               |
| `--gentle`                                             | off                  | High performance, turned off | a quarter of the cores, 2 file readers, low priority                                     |
| `--clips`                                              | off                  | Find clips in longer videos  | find clips in longer videos                                                              |
| `--cropped-clips`                                      | off                  | Also find cropped clips      | with `--clips`: also clips cropped off-centre or to another shape, placed by their sound |
| `--deep-damage-check`                                  | off                  | Check every frame for damage | decode every frame of each copy about to be kept, not only H.264/HEVC keyframes          |
| `--all`                                                | off                  | Include hidden files         | include dotfiles, `.git`, `node_modules`                                                 |
| `--text`                                               |                      |                              | readable text instead of JSON                                                            |
| `--merge PLAN --groups N,M`                            |                      | Merge, Merge all             | join each listed overlap group into one re-encoded video; the parts stay                 |
| `--preview` (with `--merge`)                           |                      | the Merge dialog             | print what each merge would make (output, cuts, parts); nothing is written               |
| `--into N=FOLDER` (with `--merge`, repeatable)         |                      | the dialog's Saved in        | put group N's merged video in FOLDER instead of beside its first part                    |
| `--delete PLAN`                                        |                      | Move to Trash                | apply a saved plan: re-verify, Trash, take the trashed files out of the saved results    |

Fingerprints are cached in `~/.cache/dedupe` (or the folder of `$DEDUPE_CACHE`); damage verdicts in `verified.marshal` beside them.

## Confidence ("match %")

Computed in the app (`conf()` in src/app/app.ts), not the scanner:

- Identical bytes: 100%.
- Similar: `1 − distance ÷ (limit + 1)`, where distance is the average number of differing bits (of 64) and limit is the current strictness (12 for video). At the default: 0 bits = 100%, 1.3 = 90%, 5 = 62%, 12 = 8%.
- With a soundtrack, multiplied by `0.5 + 0.5 × sound`.
- A group shows its lowest copy's value.
