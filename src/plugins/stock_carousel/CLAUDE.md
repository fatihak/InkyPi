# Stock Carousel plugin — CLAUDE.md

Guidance for working on the InkyPi **Stock Carousel** plugin
(`src/plugins/stock_carousel/`). It renders a single stock as a detail page
(candlestick chart + moving averages + stat grid) and rotates to the next stock
in the user's list on every render. Current version: **1.0.14**.

Sits alongside two other stock plugins — `stock_tracker` (multi-ticker grid with
sparklines) and `stock_heatmap` (Trading 212 treemap). This one is the
one-stock-at-a-time deep view.

## Files

| File | Purpose |
|---|---|
| `stock_carousel.py` | Plugin class `StockCarousel(BasePlugin)`. Parses settings, advances the carousel pointer, fetches quotes/history via `yfinance`, draws the image with Pillow. |
| `settings.html` | Web-UI form: a dynamic list of stock rows. Each row is ticker + fuzzy search + display name + range radios + **chart-style radios (Candlestick / Line)** + **50-day / 200-day MA checkboxes** + remove. No global options. Reuses `handleFastLookup` + `market_map.json`. |
| `build_market_map.py` | Builds `market_map.json` (fuzzy-search symbol library). Copied verbatim from `stock_tracker`. Auto-invoked on module load only if the file is missing/tiny. |
| `market_map.json` | ~7,500 symbols, `{s, n, e}` entries. Shipped (copied from `stock_tracker`). Served to the browser at `/images/stock_carousel/market_map.json`. |
| `fonts/` | Bundled TrueType fonts (BBC Reith Sans + Arial), copied from `stock_tracker`. Needed by `_load_font`. |
| `plugin-info.json` | InkyPi metadata. `id`/`class` must match the folder + module + class names. `version` is ignored by core. |
| `icon.png` | Plugin-list icon (must be named exactly `icon.png`). |
| `README.md` / `CHANGELOG.md` | User-facing docs + release notes (committed). |
| `CLAUDE.md`, `last_settings.json`, `carousel_state.json` | Gitignored — local guidance / runtime state. |
| `stock_tracker_plugin_for_reference/`, `venv/` | Gitignored scratch. Remove before committing. |

## How settings flow

- Everything is **per-stock** — numbered fields per row: `ticker_N`, `name_N`,
  `range_N` (`1d 1w 1mo 3mo 6mo ytd max`), `chart_N` (`candle`/`line`, radio,
  `candle` default), `ma50_N` / `ma200_N` (checkboxes; submit `"true"` only when
  ticked). There are no global options. Rows are created in JS with a monotonic
  counter, so indices can have gaps after removals.
- **Checkboxes must be plain `<input type="checkbox">`.** The shared
  `.toggle-checkbox` class in `main.css` sets `opacity:0; width:0; height:0` and
  only works with an adjacent `.toggle-label` slider — a bare `toggle-checkbox`
  is invisible and unclickable, which is why the earlier global MA toggle never
  did anything.
- `_parse_stock_settings()` reads the numbered fields **by whatever indices are
  present** (sorted), drops rows with a blank symbol, and falls back to
  `DEFAULT_STOCKS` if nothing is set.
- Clicking a fuzzy-lookup result always overwrites that row's `name_N` field
  (it was previously only filled when blank, which left a stale display name
  when swapping the symbol on an already-populated row).
- Form pre-fill has two sources, same split as `stock_tracker`:
  1. **Saved playlist instance** — `pluginSettings` JS object (wins when editing
     a saved instance).
  2. **`last_settings.json`** — written by `generate_image()` on every render,
     read back by `generate_settings_template()` as `stock_last`; only used for
     the dev "Update Now" flow, which never writes the device config.

## Carousel pointer — how rotation works

InkyPi's built-in cycling rotates between *separate* plugin instances in a
playlist, not within one. So this plugin manages its own index:

- `carousel_state.json` in `PLUGIN_DIR` holds `{ "<key>": {"index": N,
  "updated": iso} }` where `<key>` is a short sha1 of the ordered
  `SYMBOL:range` list.
- Every `generate_image()` call reads the index, renders `stocks[index % len]`,
  then writes back `index + 1`. **Every call advances** — including the dev
  "Update Now" preview — which matches the intended "different stock every time
  it's called" behaviour.
- The file only ever stores the current list's key (it is rewritten, not
  merged), so it can't grow. Editing the stock list changes the key and starts a
  fresh rotation from 0.

## Rendering

Pillow (`PIL.ImageDraw`) for drawing, like `stock_tracker` / `stock_heatmap` —
no matplotlib. `numpy` is used only for the Line-chart gradient-fill math (see
below), not for any other drawing. Layout: black header bar, full-width
candlestick (or line) chart in
the top ~55–60 %, a label/value stat grid below (5 columns landscape, 2 when
narrow/vertical), a one-line footer. Geometry is computed from
`device_config.get_resolution()` (W/H swapped when `get_config("orientation") ==
"vertical"`); defaults to 800×480 when `device_config` is `None` (offline tests).

- Candle colour: `UP_GREEN (28,160,60)` when `close >= open`, else
  `DOWN_RED (210,45,45)`. Saturated on purpose so they quantise cleanly on the
  7-colour e-ink palette (same rationale as `stock_heatmap`).
- The header is **two rows that auto-size to their fonts**: `row1_h =
  max(f_sym, f_price)`, `row2_h = max(f_name, f_chg)`, `header_h = 6 + row1_h +
  5 + row2_h + 6`, and each item is bottom-aligned within its row. So changing
  `f_sym` (ticker, default 36) / `f_name` (company name, default 30) / `f_price`
  / `f_chg` in `_render()` is all it takes — the bar height and `chart_top`
  follow. Ticker + price on top, company name + arrow/change/range below. The
  change colours use brighter green/red (`HEADER_UP`/`HEADER_DOWN`) on the black
  bar; the arrow size and gap scale off `f_chg.size`; the company name is
  truncated to `arrow_x - pad - 14` so it can't collide with the change text.
- Per-stock `chart` (`candle`/`line`) picks candlesticks vs a close line.
- **The Line style fills the area under the close line with a top-to-bottom
  gradient** — `_draw_line_gradient_fill`: a faded tint (`LINE_FILL_UP`
  `(215,238,215)` / `LINE_FILL_DOWN` `(238,215,215)`) right beneath the line,
  fading to white by the bottom of the chart, same idea as `stock_tracker`'s
  `_draw_sparkline`. That version loops pixel-by-pixel, fine for a small
  sparkline; here the chart is much wider, so it's vectorised with `numpy`:
  `np.interp` gets the line's y for every column, then the whole `(rows,
  cols)` gradient + alpha mask (only below the line) is built as one array and
  pasted in via `Image.fromarray(..., "RGBA")`. Only the Line style gets a
  fill — candlesticks and the MA overlays are unchanged.
- **Traded volume** is a thin bar strip carved out of the bottom of `plot_box`
  in `_render`, capped at 20% of its height (`vol_h = int((py1 - py0) * 0.20)`
  — `int()` truncates so it can't round over 20%), with a small fixed gap
  above it. The remaining space becomes `price_plot_box`, which is what gets
  passed to `_draw_price_axis`, `_draw_candles`/`_draw_close_line`, `_draw_ma`
  and the MA legend — `plot_box` itself (unshrunk) still goes to
  `_draw_time_axis` so date labels/gridlines stay anchored to the very bottom,
  below the bars. `_draw_volume_bars` colours each bar like its candle
  (`VOLUME_UP`/`VOLUME_DOWN`, muted tints of `UP_GREEN`/`DOWN_RED`) scaled to
  the tallest bar *in the visible window* (not an absolute scale, so it never
  matches across ranges or stocks). Skipped entirely — `price_plot_box` just
  equals `plot_box` — when `d["volumes"]` is empty, all-zero (FX pairs report
  `0`), too short, or the computed strip would be under 8px; this is why
  `fetch_stock` returns a `"volumes"` list (from `hist["Volume"]`, same length
  and index alignment as `"candles"`) alongside the OHLC data.
- **Diagonal lines (the close line and both MAs) are anti-aliased** via
  `_draw_smooth_polyline`: `ImageDraw.line` has no AA, so they render `3x`
  supersampled on a transparent RGBA layer (`joint="curve"`, rounded caps),
  downscale with LANCZOS, and composite back with `image.paste(layer, ..., layer)`.
  This is why `_render`, `_draw_ma` and `_draw_close_line` take the `image`, not
  just the `ImageDraw`. Candles/wicks/text stay crisp (drawn straight onto `draw`).
- MA lines are always lines: `MA50_COLOR` = faded purple `(162,116,196)`,
  `MA200_COLOR` = blue `(38,98,208)`. Each MA is fetched/drawn only if that
  stock's checkbox is on (`fetch_stock(..., want_ma50, want_ma200)` filters the
  `ma` dict). Note: neither colour is a native Inky Impression ink, so on
  hardware the purple 50-day may quantise toward blue/magenta.
- Y-axis follows the candles. A requested MA may pull the axis out, but only up
  to `cspan * 1.8` so the candles keep ≥ ~55 % of the height. An MA that still
  falls outside the window is clipped by `_draw_ma` (returns `False`) and the
  legend shows `"50-day MA (off-scale)"` so the user knows it's active. This is
  common on 1D/1W ranges when price is far from its average — MAs read best on
  3M+ ranges.
- `_draw_time_axis` puts 6 (landscape) / 4 (narrow) evenly-spaced date labels +
  faint vertical gridlines along the bottom, drawn before the series.
- Stat-grid text: label `_load_font(12)`, value `_load_font(14, bold)`. Row
  height and the label/value gap are **derived from the fonts' actual
  rendered ink** (`draw.textbbox((0, 0), "Ag", font=...)`), not hand-picked
  pixel constants — earlier fixed values (36/34 row height, a flat `cy + 20`)
  went through several rounds of shrinking for the volume strip and the
  5-column layout and eventually left rows nearly touching. `"Ag"` gives a
  worst-case ink height (a cap-height ascender plus a descender) for our short
  label/value strings; `val_offset = lab_ink_h + 6` positions the value below
  its label, and `stat_row_h = val_offset + val_ink_h + 8` guarantees an 8px
  gap before the next row's label. If you need to reclaim vertical space here,
  shrink the two constants (`6` and `8`) or the fonts themselves — don't go
  back to a fixed `stat_row_h`/offset, since that's exactly what let the rows
  crowd.
- `stat_cols` is 5 on landscape/wide layouts (2 when `narrow`) — with the 13
  items from `_stat_items`, 5 columns packs them into 3 rows (`ceil(13/5)`)
  instead of 4, so Dividend Yield lands inside the grid instead of stranded
  alone on an otherwise-empty last row, and the freed row goes to the chart.
  At typical landscape widths (`cell_w = (width - 2*pad) / stat_cols`, e.g.
  ~155px at 800px wide) every label/value still fits with room to spare; if a
  future stat has a much longer label or value, re-check it still fits before
  adding it.
- `_time_to_x` maps a timestamp to an x pixel using candle **index** spacing
  (no weekend gaps) so MA overlays line up with the candles.
- Up/down triangles are polygons (`_draw_arrow`) — BBC Reith Sans has no ▲/▼.

## Data source

Yahoo Finance via `yfinance` — no API key. One `yf.Ticker` per render:

- `.history(period, interval)` per the range's ladder in `RANGE_STRATEGIES`
  (first strategy that returns >2 rows wins; later entries are weekend/holiday
  fallbacks). Extends `stock_tracker`'s ranges with `1w` (`5d/30m`), `ytd`
  (`ytd/1d`) and `max` (`max/1wk`).
- `.fast_info` for open / day high-low / previous close / volume / market cap /
  52-week high-low / currency; `.info` (best-effort, wrapped in try/except) for
  `trailingPE`, `trailingEps`, `dividendYield`.
- MA overlay: a second `.history(period="2y", interval="1d")` → `rolling(50)` /
  `rolling(200)` means, tz-normalised to naive UTC and clipped to the window.

Gotchas learned:

- **`dividendYield` is already a percentage** in the `yfinance` build used here
  (AAPL `0.34` → "0.34%"). Do **not** multiply by 100. `trailingAnnualDividendYield`
  is an unreliable fallback (correct for AAPL, garbage for `VOD.L`) — not used.
- **`trailingPE` can be `0`** for a loss-making company (`VOD.L`) — treated as
  unavailable ("—").
- **`_load_font` fallback to `ImageFont.load_default()` ignores the size arg**
  (fixed ~10 px bitmap). A warning is logged if it is hit; keep real fonts in
  `fonts/`.
- **London quotes are in pence** (`GBp`); `_format_price` divides by 100.
- Any missing scalar renders as "—" via `_is_num` / the `_fmt_*` helpers —
  never crash on `None`/`NaN`.
- Plugin static files are served at `/images/<plugin_id>/<file>`, so
  `settings.html` fetches `/images/stock_carousel/market_map.json` (not
  `stock_tracker`).

## Dev workflow

- Dev server from the repo root: `python src/inkypi.py --dev`, web UI on
  port 8080, pick **Stock Carousel**. Changes to `stock_carousel.py` need a
  server restart; `settings.html` may need one too (templates can be cached).
- **A zero-byte `settings.html` makes the settings page render blank** (the base
  class still points the include at it). Keep the file populated.
- Offline render: instantiate `StockCarousel({"id": "stock_carousel"})` and call
  `generate_image({...}, device_config)` in a loop with a stub `device_config`
  (`get_resolution()` + `get_config("orientation")`); pass `None` to use
  800×480. Delete `carousel_state.json` first for a clean rotation.
- When bumping the version, update all three: `plugin-info.json` `"version"`,
  `__version__` in `stock_carousel.py`, and `CHANGELOG.md`.
