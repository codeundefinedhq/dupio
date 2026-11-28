# App

> The UI in index.html: groups, ticks, auto-tick, sorting, zoom, thumbnails, scrolling

## Model

- `report` is the scan result; `report.groups[gi]` never changes order. `order` is the sorted list of `gi`.
- **Ticks live in `ticks` (a Map keyed `gi:fi`), not in the checkboxes**: the DOM is redrawn on every re-sort, zoom release and Collapse/Expand all. Ticked = goes to the Trash.
- File `fi` of a group: the kept copy (or copies) first, then `remove[]` (`fileOf()`).
- Ticks are saved into the report shortly after each change (`saveTicks`) and restored on _Load saved results_.

## Auto-tick (`sure()`, `autoGroup()`)

Never tick unless sure:

- **Identical bytes**: always.
- **Similar**: only when match ≥ the _Auto-tick match_ box (default 90%), sound ≥ the _sound_ box (default 0.8) when there is sound, not mirrored, and not a sharper clip.
- **Kept copy not proven sound** (`keep_damage` set, or `keep_checked` false, as in a report from before the check): nothing in the group is ticked, and it shows Damaged or Not checked instead of Recommended. The scanner keeps such a copy only when no copy is proven sound. Fail safe: see docs/architecture.md. A damaged copy beside a sound keeper is ticked by the usual rule: trashing it loses nothing.
- Every group keeps at least one copy; if the best copy is missing, the best one still there is kept.
- **Tick all** ticks every suggested removal; it still leaves the keeper and sharper clips alone. **Untick all** clears everything.
- Per group: **Auto** (the rule above), **Skip** (nothing), **Trash all** (everything; the group turns red and the confirm warns).

## Tiles

- Click the tile to toggle Keep/Trash; click the **thumbnail** to open the file in its default app; Space toggles, Enter opens, ←/→ move between tiles (folded groups skipped).
- **Badges** (small, bottom-right of the thumbnail, clear of the Keep/Trash pill; informational only): Damaged (the ffmpeg message in its tooltip) / Recommended (never on a damaged copy) / Full video / Sharper, match %, sound.
- **Details line** (`infoHTML()`): fields that differ between a group's copies are highlighted and moved first, most noticeable first: length, resolution, size, format, codec, bitrate. Bitrate is highlighted only when it is the only difference. When sizes round to the same text, more digits are shown until they differ.
- _diff_ (picture difference in bits) is a chip at the thumbnail's bottom-left, shown only when it is above 0.0 (0.0 says nothing the match % doesn't). _clip a–b s_ sits in the details line. Both have tooltips.

## Toolbar and Footer

- **Sort** buttons: Best match, Biggest saving (space freed keeping one copy), Largest file, Most copies, Name. The hidden `#sort` select holds the value for saved settings.
- **Collapse all / Expand all**: one button. A group folds from its ▾ arrow or a click on its header.
- **Zoom** (footer): tile width 170–360 px. Below 210 px the layout tightens and tile buttons show on hover. Results with more than 500 files start at the smallest size until you move the slider; the slider value is then remembered (localStorage).
- **Scan** with no folder opens the folder picker, then scans unless saved results were loaded or the prompt was cancelled.

## Rendering and Scrolling

- Every group is in the page at once (no paging), so the scrollbar is the real length. Only `#out` scrolls, between the fixed header and footer.
- `content-visibility: auto` skips laying out groups off screen. Each group's `contain-intrinsic-size` is an estimate (`sizeGuess()`), re-measured from a drawn group by `calibrate()` (columns from the grid, tile and header heights, a folded header). 1,000 groups render in about 250 ms and the scroll length moves under 0.2% while scrolling.
- Collapse/Expand all and zoom release redraw instead of toggling, because groups off screen remember their old height.

## Thumbnails

- `main.js` makes them with `qlmanage -t` (Quick Look), 4 at a time, **newest request first**, cached on disk by path + size + mtime.
- The page asks only for tiles within 300 px of the visible area (IntersectionObserver rooted on `#out`), caches each file's answer for the session, and drops the image again when a tile is more than 3,000 px away.
