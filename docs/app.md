# App

> The UI in src/app/index.html and src/app/app.ts: groups, ticks, auto-tick, sorting, zoom, thumbnails, scrolling

## Header

The brand logo sits at the left of the toolbar, before the folder box (`assets/logo-black.svg`, `logo-white.svg` in dark mode, as in the README); the folder box takes the space that is left. Below 1080 px of window width the logo is hidden, so it never pushes Scan off the window.

## Model

- `report` is the scan result; `report.groups[gi]` never changes order. `order` is the sorted list of `gi`.
- **Ticks live in `ticks` (a Map keyed `gi:fi`), not in the checkboxes**: the DOM is redrawn on every re-sort, zoom release and Collapse/Expand all. Ticked = goes to the Trash.
- File `fi` of a group: the kept copy (or copies) first, then `remove[]` (`fileOf()`).
- **What you chose is saved** into the report shortly after each change (`saveChoices`) and restored on _Load saved results_: every file's tick, which groups are folded, and the view settings (Sort, Auto-tick match, the sound threshold). The scan options stay as the scan was run. A group you ticked whole comes back whole; if instead the copy you kept went missing since, that group is picked again (keeping one copy), so a deletion elsewhere never turns into trashing every copy.
- **After Move to Trash** the results stay: the trashed files leave their groups, and a group with no duplicate left goes; the rest keep their ticks and folds (docs/architecture.md, "After the Trash"). The choices are saved at once before the Trash step, not after the usual 400 ms, so the ticks that come back are the ones on screen. When the scanner could not update the saved results, the list clears and asks for a rescan.

## Auto-tick (`sure()`, `autoGroup()`)

Never tick unless sure:

- **Identical bytes**: always.
- **Similar**: only when match ≥ the _Auto-tick match_ box (default 90%), sound ≥ the _sound_ box (default 0.8) when there is sound, not mirrored, not a cropped clip (badge "cropped": its edges were cut off, maybe on purpose), and not a sharper clip.
- **Kept copy not proven sound** (`keep_damage` set, or `keep_checked` false, as in a report from before the check): nothing in the group is ticked, and it shows Damaged, Not proven sound (a reason starting "not proven sound" or "not checked": a .ts broken only at its ends, or a check that could not run) or Not checked instead of Recommended. The scanner keeps such a copy only when no copy is proven sound. Fail safe: see docs/architecture.md. A damaged copy beside a sound keeper is ticked by the usual rule: trashing it loses nothing.
- Every group keeps at least one copy; if the best copy is missing, the best one still there is kept.
- **Tick all** ticks every suggested removal; it still leaves the keeper and every file in a keep-both group (a sharper clip, videos sharing footage) alone. **Untick all** clears everything.
- Per group: **Auto** (the rule above), **Skip** (nothing), **Trash all** (everything; the group turns red and the confirm warns).

## Tiles

- Click the tile to toggle Keep/Trash; click the **thumbnail** to open the file in its default app; Space toggles, Enter opens, ←/→ move between tiles (folded groups skipped).
- **Chips** on the thumbnail, small text, informational only; the Keep/Trash pill is top-left. Top-right: match %. Bottom-left: diff (picture difference in bits), shown only when above 0.0, since 0.0 says nothing the match % doesn't. Bottom-right: Damaged, Not proven sound or Not checked (the reason in its tooltip), Recommended (never on a copy not proven sound), Full video, Sharper, sound, and the clip's place in the longer video (`clip 10–22s`).
- **Details line** (`infoHTML()`): fields that differ between a group's copies are highlighted and moved first, most noticeable first: length, resolution, size, format, codec, bitrate. Bitrate is highlighted only when it is the only difference. Sizes are drawn from bytes, at most 3 digits before the point (999 KB, then 1.0 MB); when they round to the same text, up to 3 decimals are shown until they differ, and exact bytes only if even that does not.

## Toolbar and Footer

- **Sort** buttons: Best match, Biggest saving (space freed keeping one copy), Largest file, Most copies, Name. The hidden `#sort` select holds the value for saved settings. Under every sort, a group with fewer than two copies left ("Nothing to clean up", `groupOff()`) goes last: it has nothing to act on.
- **Collapse all / Expand all**: one button. A group folds from its ▾ arrow or a click on its header.
- **N groups fully trashed** (footer, red): each click scrolls to the next group below the middle of the list that would keep no copy, outlines it briefly, and goes back to the first after the last.
- **Merge** (on a group of videos sharing footage) and **Merge all (N)** (footer, shown when there are such groups): join each group into one new video (docs/scanner.md, "Merging Videos That Share Footage"). Both open a preview dialog first (`askMerge()`, `previewHTML()`): the merged video's bar coloured by part, each part's place and the stretch used, and a tick per group when there are several; each group is a card that folds like the list's groups (more than 2 start folded). **Saved in** under each merged video's name says where it goes: by default beside the group's first (longest) part; the list offers every part's folder (they may be in several, and the note says so) and **Another folder…** (the folder picker). A folder outside the scanned one is allowed, with a note that a new scan of the scanned folder will not list the merged video. Changing it runs the preview again (`drawMergeDialog()`; unticked groups and opened cards stay); a folder the scanner cannot write into falls back to the default with a toast, so the list stays to pick again. After merging, the list goes to the first merged group and marks it for 2 s (`landOn()`): a merged group has nothing left to clean up, so it often sorts far down. One merge's toast names the file and its folder; the merged tile has Open and Finder. Each part's row works like a tile: its thumbnail opens it (on the first click only; a button, so Enter does too), a double-click elsewhere on the row opens it, and **Open**, **Finder** and **Copy** do what a tile's do. **Merge** keeps the first focus, so Enter still merges. The toast is a `popover`, shown again on each message so it sits above an open dialog; as a plain fixed element it was hidden under the dialog's backdrop. Nothing is encoded until **Merge** there. **Move the parts to the Trash once merged** (off unless you tick it; remembered in localStorage) sends each merged group's parts that would be ticked through the usual Trash step (`trashParts()`), every other group sent whole as kept; The progress bar and Cancel work as in a scan. Its timeline bars read as the whole and its pieces: the merged video's bar is full, each part's shows its stretch of it (`clip_at`, `timeline()`). The group then shows the merged video first (Merged badge, focused, so Enter opens it) with its parts ticked for the Trash, saved into `dedupe-report.json` like any tick; **Auto** and **Tick all** tick them the same way. A part the merged video does not hold all of (`lost` in the report: HDR or surround sound this ffmpeg could not keep; "what it lost is unknown" for a merge by an older version) stays unticked with a _not ticked: …_ note.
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
  P->>P: drawPreview(): render(true), then the ticks so far by path
  S->>M: the report on stdout, at the end
  M->>P: scan() resolves: scanEnded() carries ticks and folds into show(report)
```

- **Where**: `found_groups()` in `src/scanner/runtime.py` writes one `@groups<TAB>json` line per batch (only with `DEDUPE_PROGRESS=1`, the app's runs); `dedupe.py` and `pipeline.py` call it where each batch is final; `log()` in `main.ts` relays them; `onGroups` / `drawPreview()` / `scanEnded()` / `setIncomplete()` in `app.ts` show them.
- **Same format, same order as the report**: each batch is built by the function that builds its part of the report (`exact_json`, `video_json`), and the batches add up to the report's groups in order.
- **Usable like finished results, except the Trash**: ticks, folds, sorting, zoom, Open, Quick Look and the group buttons all work while scanning. "Move to Trash" stays off (`incomplete` in `updateSum()`), because `dedupe-plan.json` is only written when the scan ends and the Trash step needs it. Each batch only appends groups, so folds (by group number) hold; the ticks the user changed (`touched`, by path) are put back after each redraw. A fixed notice under the header's top-right corner (`#notice`) says the results may still change; it floats over the list (takes no room), has no × until the scan ends, and appears only with the first group: over "Scanning…" or an empty list it would warn about results that are not there. Until the first group comes in, the list says "Scanning…" in the same style as "No duplicates found." The results footer (freed space, counts, zoom, the Trash button greyed out) shows as soon as there are groups, apart from the progress strip (`#prog`) above it: progress and results are separate things.
- **Step n of m**: on the right of the progress strip. `scan_steps()` in `dedupe.py` lists the steps for this run's options, `plan_steps()` in `runtime.py` holds them, and `begin_step()` prints `@step<TAB>n<TAB>m<TAB>name` as each starts. Every pass that can take minutes is a step of its own (quick check, whole-file hashing, byte compare, damage checks, each clip pass), so the count keeps moving: 10 steps by default, 14 with clips, 15 with cropped clips. A step with nothing to do still begins, so none is jumped; only a scan with no groups ends before step m (no plan to save). Damage checks that the clip and image steps ask for later show as a phase of that step, so the count never goes back.
- **Into the finished report**: the batches are the report's first groups in the same order (built by the same functions), so `scanEnded()` hands the user's ticks (by path) and folds to `show()` the way saved choices are loaded, then saves them; folds only if the keepers line up group for group. Only ticks the user changed carry over, never the preview's auto-tick: a keeper's damage verdict can land after its batch (a preview group showed Not checked, the report Recommended), and carrying the preview's empty ticks left that group unticked.
- **Cancel or error**: the groups found so far stay on screen with a notice that they are incomplete; ticks and folds still work, the Trash stays off (main.ts has no plan for them and refuses `delete`), and nothing is saved into `dedupe-report.json`. Scan again to act on them.
- **One button for Scan and Cancel** (`#scan`): while a scan, merge or Trash step runs it reads Cancel (not blue); one click sends the cancel and it reads Stopping… until the run has saved what it has. A fixed minimum width keeps the header from shifting as the label changes.
- **Options are locked while scanning**: `setBusy()` makes the options panel, the file-type tabs, the folder box and "Other files" `inert` (dimmed by `.locked`), so the settings on screen are the ones the results were made with. `inert`, not `disabled`, so each control keeps its own rule afterwards (cropped clips needs clips).

## Thumbnails

- `src/app/main.ts` makes them with `qlmanage -t` (Quick Look) on macOS and with ffmpeg elsewhere (videos and images only), 4 at a time, **newest request first**, cached on disk by path + size + mtime + ctime.
- The page asks only for tiles within 300 px of the visible area (IntersectionObserver rooted on `#out`), caches each file's answer for the session, and drops the image again when a tile is more than 3,000 px away.
