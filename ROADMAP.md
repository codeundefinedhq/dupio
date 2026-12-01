# Dupio — Roadmap

> What is built, what is partly there, and what is not. ✅ built · 🟡 partial · ⬜ not yet

## What is Dupio?

A duplicate finder for macOS, Linux and Windows. It finds identical files, and videos and images that show the same thing even when re-encoded, resized, converted, mirrored, trimmed or cut from a longer video. You review the groups in an app and move what you tick to the Trash; nothing is ever deleted outright.

## Implementation Status

### Scanner (`src/scanner/`: `dedupe.py` and its modules)

| Feature                                                                                                                                    | Status |
| ------------------------------------------------------------------------------------------------------------------------------------------ | ------ |
| Identical files: size → head/tail → full hash → byte compare                                                                               | ✅     |
| Similar videos: frame fingerprints, mirrored copies, black bars, soundtrack check                                                          | ✅     |
| Similar images, across formats (HEIC/JPEG/PNG/WebP)                                                                                        | ✅     |
| Clips cut from a longer video (`--clips`)                                                                                                  | ✅     |
| Sharper clips kept and listed as their own group                                                                                           | ✅     |
| Keeper choice: quality, junk names, the same-folder naming rule (family words count)                                                       | ✅     |
| Saved plan, re-verified before the Trash (`--delete`)                                                                                      | ✅     |
| Results kept after the Trash: trashed files and groups left without a duplicate removed, caches forget only the trashed files              | ✅     |
| Fingerprint cache (`~/.cache/dedupe`)                                                                                                      | ✅     |
| Damaged copies never kept while a sound copy exists; Damaged badge in the app                                                              | ✅     |
| .ts recordings joined mid-stream match their stream copies and re-encodes                                                                  | ✅     |
| Partial overlaps (0–100 s and 50–150 s of one recording) listed together, all kept, chained through any number of videos (with Find clips) | ✅     |
| Merge a group of videos sharing footage into one re-encoded video, per group or all at once; parts kept until trashed                      | ✅     |
| Damage only in the soundtrack is caught (the first audio track is decoded too)                                                             | ✅     |
| Damage hidden in h264/HEVC non-keyframes caught with `--deep-damage-check` (off by default: about 30x slower on those files)               | ✅     |
| A WMV packet ASF drops silently is not caught                                                                                              | ⬜     |
| Trimmed copies (a few seconds cut from the start or end), with Find clips                                                                  | ✅     |
| Clips cut mid-scene or encoded with other keyframes (checked on frames decoded at exact times)                                             | ✅     |
| Clips cropped evenly by up to about 30% (marked cropped, never auto-ticked)                                                                | ✅     |
| Clips cropped off-centre or to another shape (9:16, 1:1), or with under 3 keyframes, found by sound (`--cropped-clips`, off by default)    | ✅     |
| Clips cropped by over a third, or off-centre or to another shape without their sound                                                       | ⬜     |
| Clips with fewer than 3 keyframes, with or without sound, read in full and placed to the frame                                             | ✅     |
| Clips: a same-resolution cut at over 1.5x the bitrate is kept as the better copy                                                           | ✅     |

### App

| Feature                                                                                    | Status |
| ------------------------------------------------------------------------------------------ | ------ |
| Scan with progress, cancel, gentle mode; Scan with no folder opens the picker              | ✅     |
| Groups shown while the scan runs (usable, Trash once it ends; kept on Cancel)              | ✅     |
| Identical non-video files shown in seconds (today they wait until every video is read)     | ⬜     |
| Deep damage check: progress within a file (a long video stands still minutes)              | ⬜     |
| Cancelled scans can leave idle Python workers behind (seen from an older build)            | ⬜     |
| Load saved results with ticks and settings, or start fresh                                 | ✅     |
| Tiles: click to toggle, thumbnail opens the file, Keep/Trash badge, keyboard               | ✅     |
| Auto-tick only when sure (match ≥ 90%, sound agrees, not mirrored or cropped)              | ✅     |
| Differences highlighted and moved first on each card                                       | ✅     |
| Sort: best match, biggest saving, largest file, most copies, name                          | ✅     |
| Collapse/expand per group and all at once                                                  | ✅     |
| Zoom slider; small tiles past 500 files                                                    | ✅     |
| Steady scrollbar for thousands of groups; thumbnails on screen first                       | ✅     |
| Saved results from an older version are offered as an update (migrated, saved, then shown) | ✅     |

### Build

| Feature                                                                                            | Status |
| -------------------------------------------------------------------------------------------------- | ------ |
| `npm run build` packages the app for macOS, Linux or Windows with its own Python, numpy and ffmpeg | ✅     |
| Releases offer a `.dmg`, a Windows setup program and a `.deb`                                      | ✅     |
| Tests on every system and chip (GitHub Actions)                                                    | 🟡     |
| Signed and notarized downloads                                                                     | ⬜     |
| `npm test`: types, damage check, clips and the UI at once, about 45 s                              | ✅     |
| The app in TypeScript (`src/app/`), type-checked with the Python by `npm run typecheck`            | ✅     |
