# App

> The UI in src/app/index.html and src/app/app.ts: groups, ticks, auto-tick, sorting, zoom, thumbnails, scrolling

## Header

The brand logo sits at the left of the toolbar, before the folder box (`assets/logo-black.svg`, `logo-white.svg` in dark mode, as in the README); the folder box takes the space that is left. Below 1080 px of window width the logo is hidden, so it never pushes Scan off the window.

## Model

- `report` is the scan result; `report.groups[gi]` never changes order. `order` is the sorted list of `gi`.
- **Ticks live in `ticks` (a Map keyed `gi:fi`), not in the checkboxes**: the DOM is redrawn on every re-sort, zoom release and Collapse/Expand all. Ticked = goes to the Trash.
- File `fi` of a group: the kept copy (or copies) first, then `remove[]` (`fileOf()`).
- **What you chose is saved** into the report shortly after each change (`saveChoices`) and restored on _Load saved results_: every file's tick, which groups are folded, and the view settings (Sort, Auto-tick match, the sound threshold). The scan options stay as the scan was run. A group you ticked whole comes back whole; if instead the copy you kept went missing since, that group is picked again (keeping one copy), so a deletion elsewhere never turns into trashing every copy.

## Auto-tick (`sure()`, `autoGroup()`)

Never tick unless sure:

- **Identical bytes**: always.
- **Similar**: only when match ≥ the _Auto-tick match_ box (default 90%), sound ≥ the _sound_ box (default 0.8) when there is sound, not mirrored, not a cropped clip (badge "cropped": its edges were cut off, maybe on purpose), and not a sharper clip.
- **Kept copy not proven sound** (`keep_damage` set, or `keep_checked` false, as in a report from before the check): nothing in the group is ticked, and it shows Damaged or Not checked instead of Recommended. The scanner keeps such a copy only when no copy is proven sound. Fail safe: see docs/architecture.md. A damaged copy beside a sound keeper is ticked by the usual rule: trashing it loses nothing.
- Every group keeps at least one copy; if the best copy is missing, the best one still there is kept.
- **Tick all** ticks every suggested removal; it still leaves the keeper and every file in a keep-both group (a sharper clip, videos sharing footage) alone. **Untick all** clears everything.
- Per group: **Auto** (the rule above), **Skip** (nothing), **Trash all** (everything; the group turns red and the confirm warns).

## Tiles

- Click the tile to toggle Keep/Trash; click the **thumbnail** to open the file in its default app; Space toggles, Enter opens, ←/→ move between tiles (folded groups skipped).
- **Chips** on the thumbnail, small text, informational only; the Keep/Trash pill is top-left. Top-right: match %. Bottom-left: diff (picture difference in bits), shown only when above 0.0, since 0.0 says nothing the match % doesn't. Bottom-right: Damaged or Not checked (the reason in its tooltip), Recommended (never on a copy not proven sound), Full video, Sharper, sound, and the clip's place in the longer video (`clip 10–22s`).
- **Details line** (`infoHTML()`): fields that differ between a group's copies are highlighted and moved first, most noticeable first: length, resolution, size, format, codec, bitrate. Bitrate is highlighted only when it is the only difference. When sizes round to the same text, more digits are shown until they differ.

## Toolbar and Footer

- **Sort** buttons: Best match, Biggest saving (space freed keeping one copy), Largest file, Most copies, Name. The hidden `#sort` select holds the value for saved settings.
- **Collapse all / Expand all**: one button. A group folds from its ▾ arrow or a click on its header.
- **N groups fully trashed** (footer, red): each click scrolls to the next group below the middle of the list that would keep no copy, outlines it briefly, and goes back to the first after the last.
- **Zoom** (footer): tile width 170–360 px. Below 210 px the layout tightens and tile buttons show on hover. Results with more than 500 files start at the smallest size until you move the slider; the slider value is then remembered (localStorage).
- **Scan** with no folder opens the folder picker, then scans unless saved results were loaded or the prompt was cancelled.

## Rendering and Scrolling

- Every group is in the page at once (no paging), so the scrollbar is the real length. Only `#out` scrolls, between the fixed header and footer.
- `content-visibility: auto` skips laying out groups off screen. Each group's `contain-intrinsic-size` is an estimate (`sizeGuess()`), re-measured from a drawn group by `calibrate()` (columns from the grid, tile and header heights, a folded header). 1,000 groups render in about 250 ms and the scroll length moves under 0.2% while scrolling.
- Collapse/Expand all and zoom release redraw instead of toggling, because groups off screen remember their old height.
- **The view stays put** when the list reflows: a window resize, a zoom drag and the redraw on its release. While scrolling, the tile (or group) at the middle of the list and its distance from the middle are noted by group and tile index, so they survive a redraw. `hold()` puts them back every frame for 600 ms after the change. That window covers `calibrate()`'s second pass at 300 ms and groups near the view swapping their height guess for their real height. Tested on 900 groups at three scroll positions: zoom 360, 170 and 240, then widths of 900 px, 1600 px and full, all with the same tile in the middle.

## Results while scanning

Groups appear as soon as the scanner knows them, not only when the whole scan ends: identical files after the byte-for-byte step, similar videos after matching, then clips and shared footage, then similar images. On a large library the first groups show minutes before the clip step finishes.

```mermaid
sequenceDiagram
  participant S as dedupe.py
  participant M as main.ts
  participant P as app.ts
  S->>M: @groups (exact_json, after the identical-file step)
  S->>M: @groups (video_json: similar videos, then clips, then images)
  M->>P: "groups", batched with log and progress every 80 ms
  P->>P: drawPreview(): render(true), #out.preview
  S->>M: the report on stdout, at the end
  M->>P: scan() resolves: show(report) replaces the preview
```

- **Where**: `found_groups()` in `src/scanner/runtime.py` writes one `@groups<TAB>json` line per batch (only with `DEDUPE_PROGRESS=1`, the app's runs); `dedupe.py` and `pipeline.py` call it where each batch is final; `log()` in `main.ts` relays them; `onGroups` / `drawPreview()` / `endPreview()` in `app.ts` show them.
- **Same format, same order as the report**: each batch is built by the function that builds its part of the report (`exact_json`, `video_json`), and the batches add up to the report's groups in order.
- **Read-only until the end**: the groups under `#out.preview` take no clicks (the list itself still scrolls) and the Trash button stays off while scanning. The finished report replaces the preview, ticks and all, and it is the only thing the plan lines up with. Why not let the user tick early: the auto-tick and the damage checks are only settled for the whole report, and ticks on a preview group could be lost or land on the wrong copy when the report replaces it.
- **Cancel or error**: the preview is cleared; nothing of an unfinished scan stays on screen to act on.
- **Options are locked while scanning**: `setBusy()` makes the options panel, the file-type tabs, the folder box and "Other files" `inert` (dimmed by `.locked`), so the settings on screen are the ones the results were made with. `inert`, not `disabled`, so each control keeps its own rule afterwards (cropped clips needs clips).

## Thumbnails

- `src/app/main.ts` makes them with `qlmanage -t` (Quick Look) on macOS and with ffmpeg elsewhere (videos and images only), 4 at a time, **newest request first**, cached on disk by path + size + mtime.
- The page asks only for tiles within 300 px of the visible area (IntersectionObserver rooted on `#out`), caches each file's answer for the session, and drops the image again when a tile is more than 3,000 px away.
