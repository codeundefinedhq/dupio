# Dedupe — Roadmap

> What is built, what is partly there, and what is not. ✅ built · 🟡 partial · ⬜ not yet

## What is Dedupe?

A duplicate finder for macOS. It finds identical files, and videos and images that show the same thing even when re-encoded, resized, converted, mirrored, trimmed or cut from a longer video. You review the groups in an app and move what you tick to the Trash; nothing is ever deleted outright.

## Implementation Status

### Scanner (`dedupe.py`)

| Feature                                                                                                                                                                       | Status |
| ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------ |
| Identical files: size → head/tail → full hash → byte compare                                                                                                                  | ✅     |
| Similar videos: frame fingerprints, mirrored copies, black bars, soundtrack check                                                                                             | ✅     |
| Similar images, across formats (HEIC/JPEG/PNG/WebP)                                                                                                                           | ✅     |
| Clips cut from a longer video (`--clips`)                                                                                                                                     | ✅     |
| Sharper clips kept and listed as their own group                                                                                                                              | ✅     |
| Keeper choice: quality, junk names, family names, folder rules remembered per folder set                                                                                      | ✅     |
| Saved plan, re-verified before the Trash (`--delete`)                                                                                                                         | ✅     |
| Fingerprint cache (`~/.cache/dedupe`)                                                                                                                                         | ✅     |
| Damaged copies never kept while a sound copy exists; Damaged badge in the app                                                                                                 | ✅     |
| A .ts recording joined mid-stream and its copies: frames at the same time are read at different moments (ffmpeg normalises their timestamps differently), so they don't match | ⬜     |
| Partial overlaps (x 0–100 s, y 50–150 s) are not reported: neither is a copy or a clip of the other                                                                           | ⬜     |
| Damage hidden in h264/HEVC non-keyframes, in a WMV packet ASF drops silently, or only in the soundtrack, is not caught                                                        | ⬜     |
| Trimmed copies (a few seconds cut from the start or end), with Find clips                                                                                                     | ✅     |
| Trimmed copies whose keyframes are far apart on fast-changing footage                                                                                                         | 🟡     |
| Clips: a same-resolution, higher-bitrate cut is still suggested for the Trash                                                                                                 | ⬜     |

### App

| Feature                                                                                    | Status |
| ------------------------------------------------------------------------------------------ | ------ |
| Scan with progress, cancel, gentle mode; Scan with no folder opens the picker              | ✅     |
| Load saved results with ticks and settings, or start fresh                                 | ✅     |
| Tiles: click to toggle, thumbnail opens the file, Keep/Trash badge, keyboard               | ✅     |
| Auto-tick only when sure (match ≥ 90%, sound agrees, not mirrored)                         | ✅     |
| Differences highlighted and moved first on each card                                       | ✅     |
| Sort: best match, biggest saving, largest file, most copies, name                          | ✅     |
| Collapse/expand per group and all at once                                                  | ✅     |
| Zoom slider; small tiles past 500 files                                                    | ✅     |
| Steady scrollbar for thousands of groups; thumbnails on screen first                       | ✅     |
| Saved results from an older version are offered as an update (migrated, saved, then shown) | ✅     |

### Build

| Feature                                                                                             | Status |
| --------------------------------------------------------------------------------------------------- | ------ |
| `npm run build` packages `Dedupe.app`                                                               | ✅     |
| Native Apple silicon (arm64) build; today it is x64 only                                            | ⬜     |
| Signed and notarised build                                                                          | ⬜     |
| Windows/Linux: thumbnails need Quick Look, and the Trash falls back to moving files into `~/.Trash` | ⬜     |
