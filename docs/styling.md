# Styling

> CSS tokens, dark mode, and layout conventions in src/app/index.html

## Tokens

All colours come from custom properties on `:root` (`--bg`, `--panel`, `--chip`, `--line`, `--text`, `--muted`, `--field`, `--accent`, `--accent-2`, `--danger`, `--ok`, `--shadow`). Dark values are set again under:

```css
@media (prefers-color-scheme: dark) {
  :root {
    --bg: ...;
    --panel: ...;
  }
}
```

A new colour needs a token or a dark-mode override next to it (see `.info .dif`).

## Conventions

- **Classes over inline styles**: inline `style` only for computed values (`--tile`, `contain-intrinsic-size`, thumbnail `background-image`).
- **Hidden**: use the `hidden` attribute; `[hidden] { display: none !important; }` wins over any `display` rule.
- **Segmented controls**: `.seg` (and `.seg.small`) with `<button>`s; the selected one has `.on`.
- **Buttons**: `.btn`, `.btn.small`, `.btn.primary`; group actions use `.gacts button`, `.danger` for destructive ones.
- **Badges**: `.badge` plus `b-keep`, `b-ok`, `b-low`, `b-conf` (`.lo` under 70%), `b-gone`.
- **Compact zoom**: rules under `#out.compact` (tile width below 210 px).
- **Read-only areas**: `pointer-events: none` goes on the children (`#out.preview .g`), never on a scroll box: on `#out` it also stopped the mouse wheel. Controls that must not change go `inert` (dimmed by `.locked`), which keeps their own `disabled` rules for later.

## Layout

- `body` is a column: `header` (fixed height), `main#out` (the only scroller), `footer`.
- Groups: `.g` sections with `.files`, a grid of `repeat(auto-fill, minmax(var(--tile), 1fr))`; the thumbnail height is `var(--tile) × 0.625`.
- Tile states: `.f.keep` (green border), `.f.trash` (red), `.f.gone` (dashed, missing); a group keeping nothing gets `.g.wipe`.
