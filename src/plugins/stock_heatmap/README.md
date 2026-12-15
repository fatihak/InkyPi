# Stock Heatmap

An InkyPi plugin that shows your **Trading 212** portfolio as a proportional
heatmap: every open position is a tile, sized by how much of your invested value
it represents and coloured by its **daily** price change.

- **Green** tile — the holding is up on the day.
- **Red** tile — the holding is down. The bigger the move, the stronger the
  red or green (a slightly dulled, fine-grained shade, since the e-ink panel
  only has pure inks).
- **White** tile — no change data yet, or exactly flat. Every tile has a thin
  black outline.
- A 1% white margin on every side keeps the edges clear of a photo frame's
  bezel.
- Everything is drawn in the e-ink panel's own pure inks (red, green, yellow,
  black, white), so nothing turns into orange or speckled shades on the panel.
- Each position is a tile. Larger tiles show the ticker and the percentage
  change (in black, or white on the stronger red/green tiles, from about ±3.6%) with a small
  up/down triangle; the text shrinks on smaller tiles and
  is dropped on the tiniest.
- The smallest holdings that together make up 25% of your portfolio's value are
  grouped into a single **OTHERS** tile pinned to the bottom-right corner. That
  tile also shows the **CNN Fear & Greed Index** as a half-dial gauge (the
  "OTHERS" label and holding count stay above it): strong red (extreme fear) →
  lighter red (fear) → yellow (neutral) → lighter green (greed) → strong green
  (extreme greed); the needle points at the current score. The gauge needs the optional
  `fear-and-greed` package and internet access; without either, the tile just
  shows the holding count as before.

## Getting a Trading 212 API key

1. In the Trading 212 app or web, open **Settings → API (beta)**, accept the
   warning and **generate an API key**. Grant it read access to *account data*
   and *portfolio* only — placing-orders permission is not needed.
2. Trading 212 shows an **API Key** *and* an **API Secret** (the secret is shown
   only once, at creation). You need both.
3. In InkyPi, open the **API Keys** page (gear menu) and add a key named
   `STOCK_HEATMAP_SECRET` with the value `YOUR_KEY:YOUR_SECRET` — the two parts
   joined by a colon. (A bare single token also works if you have an older
   key that didn't come with a separate secret.)
4. Pick **Stock Heatmap** in the plugin list and configure it. Set **Account**
   to match the environment (Live / Practice) the key was created in.

> A `401` error from the plugin means Trading 212 rejected the credentials:
> most often the secret is missing (only the key was entered) or the **Account**
> setting doesn't match where the key was made.

Keys are environment-specific: generate the key while the app is in the same mode
(Live or Practice) you select in the plugin's **Account** setting.

## Settings

| Setting | Options | Notes |
|---|---|---|
| **Account** | Live / Practice (Demo) | Which Trading 212 environment to query. |
| **Title** | free text | Optional; defaults to *Portfolio Heatmap*. |
| **Show account value** | Yes / No | Shows your invested total in large type on the right of the header bar. Default *Yes*. |

> Weekly / monthly / yearly views were removed for now — only the daily change
> is shown. See *How the daily change is measured* below.

## Where the numbers come from

- **Holdings and value** — the Trading 212 API (`/equity/positions`, falling back
  to the legacy `/equity/portfolio`). Tile area uses each position's current
  market value; the percentages add up to your invested total (cash is ignored).
  On the legacy API, position value is only available in each instrument's own
  currency, so a portfolio mixing currencies (e.g. GBP and USD listings) will be
  sized slightly off — the current API (Key\:Secret) avoids this.
- **Daily price change** — the plugin's **own price history**. The Trading 212
  API has no previous close, day change or history, so on every update the plugin
  records each holding's live `currentPrice` to `price_history.json` in this
  folder, keyed by date. The daily change is the current price versus the most
  recent snapshot from an earlier day. Because these are Trading 212's own
  prices, the figure matches the app.
- **First-run fill-in from Yahoo Finance** — a holding with no usable earlier
  snapshot (first install, a newly opened position, or a gap of more than 5
  days) gets its last-session change from Yahoo Finance instead of showing
  blank. The Trading 212 ticker is mapped to a Yahoo symbol (`AAPL_US_EQ` →
  `AAPL`, `AZNl_EQ` → `AZN.L`, `RHMd_EQ` → `RHM.DE`…), falling back to an ISIN
  search. The plugin then stores an equivalent "yesterday" price in
  `price_history.json`, so later updates go back to comparing Trading 212's own
  prices and Yahoo isn't asked again. The header says *Initial change via Yahoo
  Finance* on the render where this happened. Holdings Yahoo doesn't know
  (delisted, unusual listings) stay white and aren't retried until the next day.

### How the daily change is measured

- **The first update after install** fills in from Yahoo Finance (above). If
  Yahoo can't be reached either, it shows no percentages and the header says
  *Recording prices*; from the next day's update onward the change fills in.
- The "earlier day" is whenever the plugin last ran on a previous calendar day.
  Run it roughly once a day (or on a schedule) and the daily change is close to
  close-to-close. If it hasn't run for more than 5 days the reference is
  considered stale and that tile shows no percentage until a fresh baseline
  builds up.
- A position opened today has no prior snapshot, so it uses Yahoo's figure
  (or shows no percentage if Yahoo has none) until the next day.
- A change bigger than 50% in a single day is treated as bad data (most often
  a stock split - the recorded price history isn't split-adjusted) rather
  than shown, so that tile shows no percentage until a fresh baseline builds.
- `price_history.json` keeps the last ~400 dates and is safe to delete (it just
  rebuilds, losing history).

## Notes

- Quotes are only as fresh as the InkyPi refresh interval you set. Instrument
  metadata is cached for 24 hours.
- Only Trading 212 Invest and Stocks & Shares ISA accounts are supported by the
  API (not SIPP).
