# Scanner

> How dedupe.py matches files, its options, and the confidence score

## Byte-for-byte (every file type)

Cheapest filter first: **size** (metadata) → **head+tail** (64 KiB each end) → **full hash** (BLAKE2b) → **byte compare** of every reported group (skipped by `--fast`). False positives are impossible here.

## Videos (needs ffmpeg)

- **Picture**: 12 frames sampled evenly, black bars cropped, each turned into a 64-bit perceptual hash (DCT, like pHash) plus the hash of its mirror image.
- **Sound**: the loudness envelope around the same points.
- **Match**: lengths agree (about 3%), at least 80% of frame pairs are within `--video-distance` bits (default 12) in one orientation, and the soundtracks don't disagree (correlation ≥ 0.9 when both have sound). Near-still videos must match within 4 bits.
- **Speed**: pairs are compared over `--jobs` forked processes (sets of 2,000+ videos). `vidmatch.py` (numpy) drops the pairs whose frames fail, a whole window of candidates at a time; the few left get the full check, so sound and still-picture rules apply as written.
- **Keeper** (`quality()`): resolution, then length, then bitrate adjusted for codec (bitrates within 1.5x count as equal), then the older file, then a name without a copy marker, then the more natural name.

## Images

One picture hash, no bar crop, within `--image-distance` (default 6, max 7) and near-equal aspect ratio. Images under 32 px a side are skipped. Identical sets are settled by the byte step first; only one copy of each goes on to the similar step.

## Clips (`--clips`)

Finds a video cut out of a clearly longer one, using keyframes with timestamps.

- The long video must be at least 1.1x the clip's length plus 2 s; clips under 10 s are not looked for.
- Each clip is checked picture by picture at its offset, and rejected if it would also fit a clip-length away (footage too uniform to place).
- A clip goes with the longest video it was found in that is being kept.
- A clip with more than 1.1x the long video's pixels is **sharper**: it is listed in a `hold` group and nothing is suggested for removal.
- Speed: clips are searched over `--jobs` forked processes (2,000+ videos), which share one index instead of copying it. `clipvote.py` (numpy) holds the index as flat arrays, each bucket sorted longest video first, and casts each clip's votes in bulk.
- Gap: copies trimmed by more than about 3% but less than the clip rule (e.g. 57 s of a 60 s video) are caught by neither step.

## Choosing What to Keep (exact groups)

- **Junk names**: if every other copy has a machine-made name (`TG - [ @X ] 2060`, hex, IMG/DSC noise), the one real name is kept without asking (`--no-auto-junk` to stop).
- **Family names**: a name with a family word (mom, dad, ...) is kept over one without (`--no-auto-kin`).
- **Folders**: in a terminal you pick which folder wins; the answer is remembered per set of folders (`--rule-depth`, `--ask-every`). `--by-name` ignores folders.
- **Same folder** (`--same-folder`): `e` the most English-like name without a copy marker, `n` the shortest, `o` the oldest.

## Options

| Option | Default | Effect |
| --- | --- | --- |
| `--types` | `video,image,other` | what to scan |
| `--min-size` / `--min-video-size` / `--min-image-size` | 1 MB / 1 MB / 100 KB | skip smaller files |
| `--all` | off | include dotfiles, `.git`, `node_modules` |
| `--video-distance` / `--image-distance` | 12 / 6 | how different pictures may be |
| `--clips`, `--clip-tolerance` | off, 5 s | find clips in longer videos |
| `--jobs`, `--io-threads` | every core, ≤ 8 | parallelism (reading files, matching videos) |
| `-l`, `--text` | | only list; readable text instead of JSON |
| `--delete [PLAN]` | | apply a saved plan: re-verify, then Trash |

Fingerprints are cached in `~/.cache/dedupe`.

## Confidence ("match %")

Computed in the app (`conf()` in index.html), not the scanner:

- Identical bytes: 100%.
- Similar: `1 − distance ÷ (limit + 1)`, where distance is the average number of differing bits (of 64) and limit is the current strictness (12 for video). At the default: 0 bits = 100%, 1.3 = 90%, 5 = 62%, 12 = 8%.
- With a soundtrack, multiplied by `0.5 + 0.5 × sound`.
- A group shows its lowest copy's value.
