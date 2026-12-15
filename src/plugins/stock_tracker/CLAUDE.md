# Stock Tracker plugin — CLAUDE.md

Guidance for working on the InkyPi **Stock Tracker** plugin (`src/plugins/stock_tracker/`).
It renders an 800×480 market-overview image (tickers, prices, % change, sparklines) for a
7.3" Waveshare e-ink display. Current version: **1.0.0**.

## Files

| File | Purpose |
|---|---|
| `stock_tracker.py` | Plugin class `StockTracker(BasePlugin)`. Parses settings, fetches quotes, draws the image. |
| `settings.html` | Web-UI form: layout dropdown, chart-range dropdown, 12 `ticker_N`/`name_N` rows, fuzzy search. |
| `build_market_map.py` | Builds `market_map.json`, the fuzzy-search symbol library. Run standalone or auto-invoked on module load if the file is missing/tiny. |
| `market_map.json` | ~7,500 symbols. Entry keys are short: `s` (symbol), `n` (name), `e` (exchange/tag). **Tracked in git** — do not regenerate casually (see below). |
| `plugin-info.json` | InkyPi metadata. Holds `"version"` (InkyPi itself ignores this field). |
| `fonts/` | Bundled TrueType fonts (BBC Reith Sans + Arial). Committed so the Pi doesn't depend on system fonts. |
| `README.md` / `CHANGELOG.md` | User-facing docs + release notes. |
| `last_settings.json`, `current_asset.step`, `commands.txt`, `old/` | Gitignored runtime state / scratch. |

## How settings flow

- `settings.html` submits `layout` (`"6"` or `"12"`), `chart_range` (`auto`/`1d`/`5d`/`1mo`/`3mo`/`6mo`/`1y`),
  and numbered `ticker_1..12` / `name_1..12` fields.
- `generate_image()` → `_parse_symbol_settings()` reads the numbered fields **positionally**:
  interior blank rows are kept as `("", "")` so a deliberate gap holds its slot (e.g. to make
  column 2 start on a fresh row); trailing blanks are dropped. Legacy comma-separated `symbols`
  string is still accepted as a fallback.
- Grid placement is by slot index: `col = idx // 6`, `row = idx % 6`.

## Two persistence paths — don't confuse them

1. **Saved playlist instance** (the real path): InkyPi serves `?instance=…` and the form
   repopulates from the `pluginSettings` JS object. This wins whenever an instance is saved.
2. **`last_settings.json`** (dev / unsaved only): the dev "Update Now" button hits `/update_now`,
   which renders but never writes config. So `generate_image()` writes the parsed rows +
   `layout` + `chart_range` to `last_settings.json`, and `generate_settings_template()` reads it
   back as `stock_last` to pre-fill the form. It's a single global "last used" — only remembers
   the most recent render across all instances.

## Gotchas learned the hard way

- **Plugin static files are served at `/images/<plugin_id>/<file>`**, not `/plugin/...`.
  `settings.html` fetches `/images/stock_tracker/market_map.json`; it also carries a small
  embedded fallback list for when that fetch fails.
- **Fonts**: `_load_font()` must build its candidate list for *both* bold and non-bold weights,
  and every bundled name must be joined with `FONTS_DIR`. If a branch leaves `candidates` empty
  it falls through to `ImageFont.load_default()` — a fixed ~10px bitmap that **silently ignores
  the size argument**. A warning is logged if that last-resort path is hit.
- **BBC Reith Sans has no ▲/▼ glyphs.** Up/down arrows are drawn as polygon triangles
  (`_draw_arrow`), independent of the font.
- **London quotes come in pence** (Yahoo currency code `GBp`). `_format_price()` divides by 100
  → `£1.17`. Other currencies map via `CURRENCY_SYMBOLS`; unknown codes get a ` CODE` suffix.
- **Percentage change is first-vs-last of the fetched window**, so the number matches what the
  sparkline draws. Colour + triangle follow the same window.
- **`build_market_map.py` drops symbols longer than 12 chars** (was 8 — raised so `^STOXX50E`
  survives). Watch this when adding tickers.
- **Adding symbol groups: merge into `market_map.json` in place**, do NOT run a full regenerate.
  The ~7,120 US equities come from a build-time network fetch of `api.nasdaq.com/api/screener/stocks`
  (equities only — ETFs are a separate curated list); a full rebuild needs network and can drift.
  Validate any new tickers against Yahoo before committing.

## Data source

Yahoo Finance via `yfinance` — the only live source. Any Yahoo-recognised symbol works
(`^…` indices, `.L`/`.PA`/`.DE`/… listings, `=F` futures, FX, crypto). `market_map.json` only
drives search suggestions. Quotes are only as fresh as the InkyPi refresh interval — avoid the
word "live" in user-facing text. History strategy per `chart_range` lives in `CHART_RANGES`
(single source of truth); each fixed range keeps its own fallbacks plus `_AUTO_STRATEGIES` as a
safety net so weekends/holidays don't yield an empty chart.

## Dev workflow

- Run the InkyPi dev server from the repo root: `python src/inkypi.py --dev`, open the web UI
  (port 8080) and pick the Stock Tracker plugin, or use "Update Now" to re-render.
- Offline render tests: instantiate `StockTracker` and call `generate_image({...})` directly with
  a dict of `ticker_N`/`name_N`/`layout`/`chart_range`; save the returned PIL image.
- When bumping the version, update all three: `plugin-info.json` `"version"`,
  `__version__` in `stock_tracker.py`, and `CHANGELOG.md`.
