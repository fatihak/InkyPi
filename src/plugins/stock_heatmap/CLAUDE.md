# Stock Heatmap plugin — CLAUDE.md

Guidance for working on the InkyPi **Stock Heatmap** plugin
(`src/plugins/stock_heatmap/`). It renders an 800×480 treemap of a Trading 212
portfolio for a 7.3" Waveshare e-ink display: tile area = position's share of
invested value, tile colour = **daily** price change. Current version: **1.1.0**.
Sibling plugin `stock_tracker` shares the font/colour idioms.

Since 1.1.0 the **OTHERS** tile doubles as a CNN **Fear & Greed** gauge (a
half-donut with a needle at the current score), keeping the "OTHERS" label and
the grouped holdings count above it. It needs the optional `fear-and-greed`
package and network access; any failure falls back to the plain OTHERS tile.

The daily change is computed from **the plugin's own recorded price history**
(`price_history.json`), not any external quote source — see *Data flow* step 4.
Weekly / monthly / yearly views were removed; `PERIODS` and `_period_change()`
still carry a `lookback_days` seam so they can be re-added by keeping a longer
history, picking an older snapshot, and restoring the Period `<select>` in
`settings.html`.

## Files

| File | Purpose |
|---|---|
| `stock_heatmap.py` | Plugin class `StockHeatmap(BasePlugin)` + the Trading 212 client, the local price-history store, the squarified-treemap layout, the PIL drawing, and the CNN Fear & Greed gauge (`_fetch_fear_greed()` / `_draw_others_gauge()`). Single module. |
| `settings.html` | Web-UI form: `environment` (live/demo), optional `title`. Dev pre-fill from `heatmap_last`; saved-instance repopulation via `pluginSettings`. (Period dropdown removed — daily only.) |
| `plugin-info.json` | InkyPi metadata (`id: stock_heatmap`, `class: StockHeatmap`). InkyPi ignores `version`. |
| `fonts/` | Bundled TrueType fonts (BBC Reith Sans + Arial), shared layout with `stock_tracker`. |
| `README.md` / `CHANGELOG.md` | User-facing docs + release notes. |
| `last_settings.json`, `instruments_cache.json`, `price_history.json`, `old/` | Gitignored runtime state / caches. `price_history.json` is `{"YYYY-MM-DD": {ticker: price}}`, pruned to the last `HISTORY_KEEP_DAYS` dates. |
| `heat_map_example.jpg`, `accuracy_issue/` | Design reference / debugging screenshots. Gitignored. |

## Rendering

Raw **PIL `ImageDraw`**, like `stock_tracker` — not the HTML/`render_image()` path,
which needs a headless Chromium binary. `generate_image()` returns a PIL `Image`
at `device_config.get_resolution()` (default 800×480, reversed if orientation is
vertical). The display layer handles final resize / e-ink quantisation.

Theme is **dark on purpose** (`BG`, `HEADER_BG`, `TILE_*` constants): it quantises
cleanly onto the 7-colour e-ink palette (greens→green, reds→red, flat→black) and
matches `heat_map_example.jpg`.

## Data flow

1. `secret = device_config.load_env_key("STOCK_HEATMAP_SECRET")` — repo-root
   `.env`, entered on the InkyPi **API Keys** page. Missing → `RuntimeError`.
2. `_fetch_positions(base, secret)` tries `GET /equity/positions` then
   `GET /equity/portfolio`. `_normalise_positions()` flattens **either** API
   generation (detected per-item: `instrument` object present ⇒ current shape;
   `ticker` key present ⇒ legacy) into
   `{ticker, name, isin, currency, current_price, market_value, value_currency, lifetime_pl_pct}`.
   `current_price` is per-share in the instrument's own currency (fine for a
   percentage change).
3. `_load_instruments()` — `GET /equity/metadata/instruments`, disk-cached 24 h
   (`INSTRUMENTS_TTL`), used only to enrich display names. Failure is non-fatal.
   `_display_ticker()` shows the symbol as Trading 212 does — it drops the
   trailing lowercase exchange letter (`SSLNl_EQ` → `SSLN`, not `SSLNL`).
4. **Daily change from local history.** `_load_price_history()` reads
   `price_history.json`. `_period_change(history, ticker, current_price, today,
   lookback_days)` = current price vs the most recent stored price on a date
   `≥ lookback_days` before today; `None` if there is none, or if the newest
   prior snapshot is more than `STALE_AFTER_DAYS` (5) old. Then
   `_record_snapshot()` overwrites today's entry with every holding's
   `current_price` and `_save_price_history()` persists + prunes. `None` ⇒ the
   tile is grey with no percentage; if *every* holding is `None` the header shows
   a "Recording prices" note instead of "Daily price change".
5. `_split_others()` walks holdings smallest-first and groups the run whose
   combined `market_value` stays within `OTHERS_FRACTION` (25%) of the portfolio
   total into one `OTHERS` pseudo-holding (skipped if fewer than 3 would be
   grouped or fewer than 3 would remain). It is **by value, not by count** — a
   concentrated portfolio keeps more individual tiles, a flat one fewer.
6. `_layout_tiles()` — `_squarify_normalised()` is the canonical Bruls/Huizing/
   van Wijk squarified treemap (ported). When `OTHERS` exists it is pinned to a
   rectangle in the bottom-right corner (area ≈ its value share, min 4%); the
   remaining holdings tile Region A (full-width band above it) and Region B (the
   strip to its left), split largest-first by area share so both fill with no
   gap. `_draw_tile()` fills a rounded rect and writes the ticker (font shrunk to
   fit, down to ~6 px) plus `±x.xx%` (or `N holdings` for `OTHERS`) when the tile
   is tall enough for both stacked; the tiniest tiles carry colour and size only.
7. **Fear & Greed gauge.** `_fetch_fear_greed()` calls `fear_and_greed.get()`
   (CNN's index, value 0-100 + rating) and returns `(value, rating_key,
   caption)` or `None` on any failure (missing package, network error). It is
   only called when an `OTHERS` group exists. `_draw_others_gauge()` then draws
   that tile as a half-donut: five zone wedges (`FG_ZONES` / `FG_ZONE_COLOURS`,
   the active one at full colour and outlined), a needle at `value`, the score
   in a hub circle and the rating word beneath — with `OTHERS` + `N holdings`
   kept at the top. It self-shrinks to fit and, if the tile is under ~90 px or
   `fg` is `None`, defers to `_draw_tile()` (the old flat OTHERS tile).

## Auth

`_t212_headers(secret)`: if the secret contains `:` → `Authorization: Basic
base64(secret)` (current API, `KEY:SECRET`); else → `Authorization: <secret>` raw
(older single token). A non-empty `User-Agent` is always sent. `_t212_get()`
retries once on HTTP 429 after a 2 s sleep.

The **current** Trading 212 API (`docs.trading212.com`) requires HTTP Basic with
`base64(API_KEY:API_SECRET)` — a key alone gives HTTP 401 on every endpoint (the
API secret is shown only once at key creation). `_fetch_positions()` collects
every attempt's status + body snippet and, on a 401/403, appends a hint about the
`live`/`demo` mismatch and the missing `:` so the web-UI error is actionable.

## Gotchas

- **No Trading 212 history / previous-close / day-change endpoint exists.** The
  API gives only live `currentPrice`, `averagePrice(Paid)` and lifetime `ppl`.
  The daily change is built from `price_history.json`, which the plugin writes
  itself on every render. Don't look for a T212 time-series endpoint or
  reintroduce an external quote source — the whole point of the local model is
  that the numbers are Trading 212's own and match the app.
- **The daily change depends on run cadence.** The reference is the newest
  snapshot from a *prior calendar day*, so it is only "close-to-close" if the
  plugin runs about daily. First run after install → no snapshot → every tile is
  grey and the header says "Recording prices". A gap of more than
  `STALE_AFTER_DAYS` days → that tile goes back to grey until a fresh baseline
  builds. A position opened today has no prior snapshot until the next run.
- **Legacy positions have no per-position market value** and no FX rate — value
  is `quantity * currentPrice` in the *instrument's* currency. A multi-currency
  portfolio on the legacy API is sized approximately; the current API's
  `walletImpact.currentValue` (account currency) is exact.
- **Fonts**: `_load_font()` builds candidates for *both* weights, each bundled
  name joined with `FONTS_DIR`; an empty branch falls through to
  `ImageFont.load_default()` (fixed ~10 px, ignores `size`) with a logged
  warning. Fonts are cached in `_FONT_CACHE` because `_draw_tile` calls
  `_load_font` in a shrink loop.
- **No third-party quote/data dependency for the portfolio.** Holdings, values
  and prices use only `requests` + `Pillow` (both core InkyPi deps).
  `yfinance`/`pandas` were removed. The **one** optional third-party package is
  `fear-and-greed` (in `install/requirements.txt` and `requirements-dev.txt`),
  used solely to draw the CNN gauge on the OTHERS tile — it is imported behind a
  `try/except`, and every code path degrades to the plain OTHERS tile when it is
  absent or the fetch fails, so it never blocks a render.
- `price_history.json`, `instruments_cache.json` and `last_settings.json` are all
  gitignored runtime state — safe to delete, they rebuild.

## Dev workflow

- `python src/inkypi.py --dev`, open the web UI (port 8080), pick Stock Heatmap,
  set the Account, **Update Now**.
- Offline render test: instantiate `StockHeatmap({"id": "stock_heatmap"})`,
  monkeypatch `_fetch_positions` / `_load_instruments`, pass a fake
  `device_config` (`get_resolution()->(800,480)`, `get_config()->{}`,
  `load_env_key()->"x"`), call `generate_image({...}, cfg)`, save the image. To
  test the daily change, pre-seed `price_history.json` with a prior date or call
  `generate_image` twice with different `current_price`s across a day boundary.
- When bumping the version, update `plugin-info.json` `"version"`,
  `__version__` in `stock_heatmap.py`, and `CHANGELOG.md`.
