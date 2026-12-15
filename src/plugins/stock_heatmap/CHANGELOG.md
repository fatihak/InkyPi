# Stock Heatmap — Changelog

## 1.8.3

- White text now starts on mid-to-high movers: `TILE_WHITE_TEXT_FROM` lowered
  from 0.90 to 0.864 coverage, i.e. from about ±4.5% to about ±3.6% (15% of
  the colour scale lower).

## 1.8.2

- **White text is back on the strongest tiles.** Ticker, percentage and arrow
  are white once a tile's ink coverage reaches 90% (`TILE_WHITE_TEXT_FROM`,
  about ±4.5% and beyond); everything else stays black. No outline.

## 1.8.1

- **Less speckly.** Ink coverage band raised from 35-85% to 72-96%, and the
  grain noise lowered (48 → 16). Mid coverages (~40-70%) are where the grain
  looks noisiest; above ~75% it reads as a colour with a light sprinkle. The
  gradient (bigger move = greener / redder) and the slight dulling are kept.

## 1.8.0

- **Graded colours are back, without the checkerboard.** The bigger the move,
  the greener / redder the tile (35% → 85% ink coverage at ±6%; capped below
  solid so the colours are a little duller). Shades are drawn as a fine,
  irregular grain of one ink + white (`_fill_grain`: fixed-seed noise +
  error diffusion) instead of 1.6.0's regular dot grid.
- Fear & Greed zones graded the same way: strong red / lighter red / yellow /
  lighter green / strong green.

## 1.7.0

- **Solid colour blocks.** The 1.6.0 dot-pattern shading looked like a
  checkerboard, so every up/down tile is now one solid green/red block; the
  percentage shows the size of the move. The Fear & Greed zones are solid too
  (red / red / yellow / green / green, white gaps between).
- **All tile text is black**, and the solid-ink outline ("halo") around text
  is removed. The gauge hub is now white with a black outline and black score.
  The header bar keeps its white text.

## 1.6.1

- **1% photo-frame margin** (`FRAME_INSET = 0.01`): the heatmap is drawn on an
  inner canvas inset 1% of the width/height on every side and pasted centred
  on a white full-size image, so nothing sits under the frame's bezel. Same
  approach as `stock_tracker`.

## 1.6.0

- **Pure e-ink colours throughout.** Simulating the 7.3" panels' quantiser
  showed the muted greens and pale reds dithering into orange/pink/blue speckle
  (and the near-black header into blue noise). Everything is now drawn in the
  panel's exact inks (black, white, red `255,0,0`, green `0,255,0`, yellow):
  - Tiles: solid red/green for big moves; smaller moves are an ordered dot
    pattern of the same ink + white (`_fill_stippled`), never another colour.
  - Fear & Greed gauge: orange removed — solid red / dotted red / yellow /
    dotted green / solid green.
  - Text pure black or white, not anti-aliased; dotted tiles give it a solid
    ink halo. The coloured percentage-text gradient was removed.
  - Header bar pure black with white text.
  - `_snap_to_inks()` maps the finished image to the ink palette without
    dithering, so the panel receives only pure inks.

## 1.5.0

- The invested total moved out of the small grey subtitle into a **large bold
  figure on the right of the header bar** (30 px, "invested" caption beneath).
- New **Show account value** setting (Yes / No, default Yes) to hide it. A
  `<select>` rather than a checkbox, so an older saved instance without the
  key still defaults to showing it.
- Settings blurb updated: the first run is now filled from Yahoo Finance.

## 1.4.3

- Ticker labels are one point smaller on every tile: `_draw_tile` drops
  `tsize` by 1 after the shrink-to-fit loop (floor still 6 px).

## 1.4.2

- Removed the black rim on the Fear & Greed gauge's active zone; the needle
  and the coloured rating caption show the current zone.

## 1.4.1

- **Bolder Fear & Greed gauge.** Zone colours are now fully saturated
  red / orange / yellow / green / deep green (`FG_ZONE_COLOURS`; neutral is
  yellow instead of grey). Every wedge is drawn at full strength with a thin
  white gap between them - inactive zones are no longer faded 32% toward the
  tile background - and the active zone is marked by a 4 px black rim
  instead.

## 1.4.0

- **No more blank first run.** Holdings with no usable local snapshot (first
  install, a new position, a >5-day gap) now get their last-session change
  from **Yahoo Finance** (`_bootstrap_from_yahoo`, plain `requests` against
  Yahoo's public chart endpoint - no new dependency). The T212 ticker is mapped
  to a Yahoo symbol (`_yahoo_symbol`), with an ISIN-search fallback. The
  percentage is Yahoo's own price vs previous close (same units, so GBp/GBP
  can't skew it); the plugin then seeds `price_history.json` with
  `T212 price / (1 + pct)` under yesterday's date, so later renders compare
  Trading 212 prices only and Yahoo isn't called again. Lookups run on 8
  threads (~4 s for 155 holdings); misses are not retried the same day. The
  header shows *Initial change via Yahoo Finance* on that render.
- **New tile style.** The grey default tile is gone: no-data / flat / OTHERS
  tiles are **white with a black outline**, and every tile is outlined. Up and
  down tiles tint from a pale green/red (`TILE_POS_WEAK` / `TILE_NEG_WEAK`, so
  even a 0.1% move shows its direction) to full `TILE_POS` / `TILE_NEG` at
  ±6%. On a strongly tinted (dark) tile the percentage + arrow now use the
  white ticker colour, since the dark green/red text vanished there.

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
