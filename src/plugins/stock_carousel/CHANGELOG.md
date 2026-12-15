# Stock Carousel — Changelog

## 1.0.19

- **Fixed: volume bars were invisible on the e-ink display.** Their pale
  green/red tints washed out to white; they now use the same green and red as
  the candlesticks.
- **Fixed: the header's up/down arrow and change/percent text didn't show on
  e-ink.** The pastel green/red is now a strong, fully saturated green
  `(0,200,0)` / red `(255,0,0)`.

## 1.0.18

- **1% white margin on every side** so the layout sits comfortably inside the
  photo frame instead of running right up to the bezel (8px / 5px at 800×480).

## 1.0.17

- **Bigger text** for easier reading on the e-ink panel: every font is up a
  notch (+2px): header, axis labels, MA legend, and stat-grid labels/values.
- **Removed the footer** ("as of … | Yahoo Finance (delayed)" and the "N / M"
  position) to free up the space for the larger text.
- A little extra clearance under the header so the top price-axis label no
  longer touches the black bar.

## 1.0.16

- **Fixed: moving-average lines weren't visible on the e-ink display.** The
  pale purple 50-day and mid-blue 200-day lines washed out on the panel. The
  50-day is now **dark burgundy** and the 200-day **navy blue** (legend
  swatches follow).

## 1.0.15

- **Fixed: grey text disappeared on the e-ink display.** The mid-grey
  `(110,110,110)` used for the stat-grid labels, axis price/date labels, footer
  and error-page text quantised away to white on the 7-colour panel. All of it
  is now drawn in black.

## 1.0.14

- **Fixed: stat-grid rows were nearly touching** — a value could sit right up
  against the label of the row beneath it (worst in the narrow layout). Row
  height and the label/value gap are now derived from the fonts' actual
  measured ink instead of hand-picked pixel constants, so there's a real,
  guaranteed gap on both sides of every value and it can't regress the next
  time a font size changes.

## 1.0.13

- A bit more padding between each stat-grid label and its value (18px → 20px
  gap) and between rows (`stat_row_h` 36/34, up from 34/32) — the 5-column
  layout from 1.0.12 had made both feel a little tight.

## 1.0.12

- Stat grid on landscape/wide layouts is now **5 columns** (was 4), so the 13
  stats pack into 3 rows instead of 4 — Dividend Yield no longer sits alone on
  an otherwise-empty last row, and the freed row gives the chart a little more
  height. The narrow (2-column) layout is unchanged.

## 1.0.11

- Volume bars are now up to **20%** of the chart's height (was 10%), more
  visible. The stat grid was tightened a little further to make room —
  `stat_row_h` 34/32 (was 38/36 landscape/narrow) and less padding around it —
  so the price area doesn't shrink much even with the taller volume strip.

## 1.0.10

- Added a **traded volume bar chart** in a thin strip under the price chart
  (capped at 10% of the chart's height, both for Candlestick and Line), one
  bar per interval, colored green/red the same way as that interval's candle.
  Skipped automatically for symbols with no volume data (e.g. FX pairs).

## 1.0.9

- The **Line** chart style now fills the area under the close-price line with a
  top-to-bottom colour gradient — a faded green/red tint right beneath the
  line, fading to white by the bottom of the chart — the same treatment as
  `stock_tracker`'s sparkline. Candlestick charts and the 50/200-day moving
  averages are unchanged.
- Added `numpy` to compute that gradient (already an existing dependency of
  the project, just not previously imported by this plugin).

## 1.0.8

- Stat grid: a little more space between each label and the value beneath it
  (the value baseline dropped from 16px to 18px below the label). Row height is
  unchanged, so the overall layout is the same.

## 1.0.7

- The header now sizes itself to its fonts. Change `f_sym` (ticker) and
  `f_name` (company name) — plus `f_price` / `f_chg` — in `_render()` and the
  header bar height and row positions follow automatically; nothing else to
  adjust. Ticker default is now 36px, company name 30px.

## 1.0.6

- Header text enlarged again: ticker 27px, price 25px, company name and change
  line 19px; header bar 68px.

## 1.0.5

- Header redesigned as two rows with larger text: ticker + price on top,
  company name + change / range on the bottom row. Ticker 24px, price 22px,
  company name and change line 17px.

## 1.0.4

- Header: the change line (up/down arrow, amount, percent) and the time-range
  label are larger; the header bar grew to fit. Replaced the middle-dot
  separators, which rendered as a missing-glyph box in the bundled font.

## 1.0.3

- The moving-average lines and the Line-style price chart are now anti-aliased
  (rendered supersampled and downscaled) so sloped strokes look smooth instead
  of stair-stepped. Candlesticks and text are unchanged.

## 1.0.2

- **Chart style and moving averages are now per-stock.** Each row in the list
  has its own Candlestick / Line choice (default Candlestick) and two
  independent checkboxes — **50-day MA** and **200-day MA**. The global chart /
  moving-average controls are gone.
- **Fixed: moving averages never appeared.** The old global toggle reused the
  shared `.toggle-checkbox` style, which makes the checkbox invisible and
  unclickable unless paired with a slider label. The per-stock checkboxes are
  plain, visible controls.
- A moving average that lands outside the on-screen price range (common on
  1D / 1W) now nudges the axis to try to fit it and, failing that, is shown as
  *"50-day MA (off-scale)"* in the legend instead of silently disappearing.
- More date/time labels along the bottom of the chart (6 across landscape,
  4 narrow) with light vertical gridlines.
- Larger text in the statistics grid.

## 1.0.1

- Moving-average lines restyled: 50-day is now faded purple, 200-day is blue
  (previously blue / amber). Both are always drawn as lines and stay optional
  (off by default).
- Settings: the chart-style and moving-average controls are grouped under an
  "Display options" box; the bar option is labelled **Bars**.
- Fixed the display name not refreshing when you pick a different symbol from
  the lookup on a row that already had a name (e.g. when editing a saved
  instance).

## 1.0.0

First release.

- Ordered watch-list on the settings page, built with the shared fuzzy symbol
  lookup (`market_map.json`); each stock carries its own chart range
  (1D / 1W / 1M / 3M / 6M / YTD / Max) chosen with radio buttons.
- Carousel behaviour: every `generate_image` call renders the next stock in the
  list and wraps at the end. The rotation pointer is kept in
  `carousel_state.json`, keyed by a hash of the stock list, so it survives
  restarts and the dev "Update Now" flow (which never writes the device config).
- Single-stock detail render (pure Pillow): black header (ticker, name, price,
  range change with ▲/▼), full-width candlestick chart — green when close ≥ open,
  red when close < open — with price gridlines and date ends, a stat grid
  (Open, Prev Close, Day High/Low, Day change & %, 52W High/Low, Market Cap,
  Volume, P/E, EPS, Dividend Yield), and a footer with the pull time and the
  "N / M" carousel position.
- Optional **Line** chart style.
- Optional 50/200-day simple moving-average overlays, computed from a longer
  daily history and clipped to the visible price window (flat reference line on
  intraday ranges; not drawn when outside the window).
- Data source: Yahoo Finance via `yfinance` — no API key. Missing fields render
  as "—". Handles `GBp` (London pence), non-USD currencies, indices and futures.
- Added `yfinance>=0.2.38` to `install/requirements.txt`.
