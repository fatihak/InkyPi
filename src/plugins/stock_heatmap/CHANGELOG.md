# Stock Heatmap — Changelog

## 1.3.2

- The percentage now **shrinks to fit** instead of being one fixed size that
  either fits or is hidden entirely. Previously a tile's percentage was
  computed once from `th`/`tw` fractions with no further backing off, so two
  differently-sized tiles that both had perfectly valid data could end up one
  showing its percentage and the other not - which looked like (but wasn't) a
  data problem, since a tile only has colour at all when `pct` is not `None`
  (`_change_colour` maps `None` to `TILE_UNKNOWN`, grey). Mirrors the shrink
  loop the ticker label already used.

## 1.3.1

- The percentage/arrow are bigger again (`psize` cap 13→17 px) and the
  percentage text is now **bold** (`pfont` was built without `bold=True` -
  it was rendering as the regular weight, thinner than it looked next to
  the always-bold ticker). Arrow size bumped to match (multiplier
  0.62→0.7 of `psize`).
- Confirmed with the user that most tiles reading as grey/no-data (not a
  display-size issue) lines up with `MAX_PLAUSIBLE_DAILY_PCT` (1.3.0)
  correctly discarding bad data on a wide scale, not a couple of isolated
  stock splits - that points to a systemic issue (most likely GBX/GBP unit
  handling for UK-listed holdings) still being tracked down; see
  `_period_change`'s warning log for affected tickers in the meantime.

## 1.3.0

- **Sanity-checks the daily change.** A real equity essentially never moves
  more than `MAX_PLAUSIBLE_DAILY_PCT` (50%) in one day; a figure like
  "+402.13%" was bad data getting through uncapped - most likely a stock
  split (Trading 212 prices aren't split-adjusted retroactively in our own
  `price_history.json`) or a day the API briefly reported a price in a
  different unit. `_period_change()` now discards (returns `None`, same as
  "no prior snapshot") any change beyond that bound and logs a warning with
  the two prices and dates involved, so an affected ticker can still be
  diagnosed from the logs. This does not change the (separate, and much more
  common) case of tiles showing no percentage at all - that's a holding with
  no prior snapshot yet (new position, or a gap longer than
  `STALE_AFTER_DAYS`), which is expected and unaffected by this.
- Muted `TILE_POS`, the tile-area "up" green - it read as an overly bright
  "acid" green in practice. `TILE_NEG` (red) was left alone.
- The up/down triangle is slightly bigger again (still smaller than the very
  first version of this feature, just not as small as the immediately
  preceding one).

## 1.2.0

- Switched from the original dark body to a **light ("day mode") body** -
  the dark theme didn't render well on the 7.3" Waveshare e-ink panel in
  practice. The header bar stays a solid dark colour (a crisp e-ink accent,
  matching `stock_tracker`/`stock_carousel`); `TILE_POS`/`TILE_NEG` (the
  green/red change colours) are unchanged, since they were already chosen
  to quantise cleanly on either body.
- Each tile's percentage now has a small **up/down triangle plus the signed
  change**, drawn independent of the tile's own fill colour so direction
  still reads clearly even on a tile that is only faintly tinted. The
  colour is a **dark green/red gradient that gets bolder (more saturated,
  not lighter) the larger the move** - always dark and readable against
  both a light tile and a saturated green/red one, rather than the
  brighter `TILE_POS`/`TILE_NEG` used for the tile's own area fill (an
  early version of this reused those area colours for the text and relied
  on a stroke outline for contrast - at this font size the outline
  overwhelmed the fill on most tiles, making the percentage unreadable on
  all but the largest few; this was dropped in favour of the dedicated,
  always-dark text gradient). Only shown when a real daily change is
  available - not for the "N holdings" OTHERS line or a grey no-data tile.
  The arrow and percentage are also sized smaller than the first pass, so
  they fit on many more tiles. The Fear & Greed gauge's own colours (label,
  needle, active-zone outline, rating caption) were updated for the new
  light background.

## 1.1.0

- The **OTHERS** tile now renders the **CNN Fear & Greed Index** as a
  CNN-style half-donut gauge (five coloured zones, a needle at the current
  score, the numeric value in the hub and the rating word beneath). The
  "OTHERS" label and the grouped holdings count are kept above the gauge, so
  the tile's real estate does double duty.
- Adds an **optional** dependency on the [`fear-and-greed`](https://pypi.org/project/fear-and-greed/)
  package. It is best-effort: if the package is missing or the CNN fetch fails,
  the OTHERS tile falls back to its plain "N holdings" rendering and nothing
  else changes. The gauge only appears when an OTHERS group exists.

## 1.0.0

First release.

- Renders a Trading 212 portfolio as a squarified **treemap heatmap** on an
  800×480 e-ink screen: tile area = the position's share of total invested value,
  tile colour = its **daily** price change (green up / red down / dark-neutral
  flat, intensity scaled to ±6 %).
- Holdings come from the Trading 212 API. Both API generations are supported —
  the current `GET /equity/positions` (`instrument` / `walletImpact` shape, HTTP
  Basic auth) and the legacy `GET /equity/portfolio` (flat shape, raw token).
  The auth scheme is chosen from whether the stored secret contains a `:`.
- Trading 212 exposes no historical data, so the daily change is computed from
  the plugin's **own price history**: every render appends each holding's live
  `currentPrice` to `price_history.json`, and the change is that price versus the
  most recent snapshot from an earlier day. This uses Trading 212's own prices
  (matching the app) with no second data source — but the first render shows no
  percentages, and the header says *Recording prices* until the next update.
  Newly-opened positions and references older than 5 days show no percentage.
  (Weekly / monthly / yearly are omitted for now; a `lookback_days` seam remains
  so they can be re-added from a longer history.)
- **Account** toggle for the Live or Practice (Demo) environment, and an optional
  custom title.
- Positions are drawn as tiles (largest first) with the ticker shown as Trading
  212 shows it (`SSLN`, not `SSLNl`); tile text scales down on small positions
  and is dropped on the tiniest. The smallest holdings that together make up 25%
  of the portfolio's value are grouped into an **OTHERS** tile pinned to the
  bottom-right corner.
- Instrument metadata is cached on disk for 24 h (rate-limited endpoint) and
  Yahoo lookups for 15 minutes.
- API key is read from the repo-root `.env` as `STOCK_HEATMAP_SECRET`, entered
  through the InkyPi **API Keys** page.
