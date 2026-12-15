# Stock Carousel

An InkyPi plugin that shows **one stock at a time** as a full detail page — a
candlestick chart with optional moving averages, plus a grid of key numbers —
and rotates to the next stock on every refresh.

You build an ordered watch-list on the settings page and give **each stock its
own chart range** (1 day, 1 week, 1 month, 3 months, 6 months, year-to-date or
max). Every time InkyPi refreshes this plugin it renders the **next** stock in
the list and wraps back to the first at the end. So if you put the plugin in a
playlist that refreshes every minute:

- 10 stocks in the list, refreshed 10 times → you see all 10, one per minute.
- 5 stocks in the list, refreshed 10 times → each stock is shown twice.

The external InkyPi schedule drives the carousel; the plugin just advances one
step each time it is asked to draw.

## What's on the screen

- **Header** — ticker, company name, latest price, and the change over the
  selected range (green ▲ / red ▼).
- **Price chart** — each stock is drawn as **Candlestick** (one candle per
  interval — **green when the close is at or above the open**, **red when
  below**; the thin wick spans the interval high–low) or a simple **Line**
  with the area beneath it filled by a top-to-bottom colour gradient (green
  tint fading to white if the stock is up over the range, red fading to white
  if down), chosen per stock (defaults to Candlestick).
- **Moving averages** — optional per stock: a **50-day** line (dark burgundy) and
  a **200-day** line (navy blue), toggled independently. They are computed from a
  longer daily history. If an average falls outside the price range currently on
  screen (common on 1D / 1W views) the chart stretches a little to try to fit it,
  and if it still doesn't fit the legend shows it as *"(off-scale)"* rather than
  drawing a misleading line. Moving averages are most useful on the 3M+ ranges.
- **Volume bars** — a strip under the price chart (no more than 20% of its
  height) with one bar per interval, coloured green/red the same way as that
  interval's candle. Not shown for symbols Yahoo doesn't report volume for
  (e.g. FX pairs).
- **Stat grid** — Open, Previous Close, Day High/Low, Day change and %,
  52-week High/Low, Market Cap, Volume, P/E, EPS, Dividend Yield. Anything Yahoo
  doesn't provide for that symbol (common for indices and futures) shows as "—".
- **Footer** — the time the data was pulled and the carousel position ("3 / 8").

## Settings

Every setting is **per stock** — each row in the list has its own:

| Setting | Options | Notes |
|---|---|---|
| **Ticker + display name** | — | Type to search by name or ticker; a typed symbol that isn't in the list is still accepted. "Add stock" appends a row; ✕ removes one. |
| **Range** | 1D / 1W / 1M / 3M / 6M / YTD / Max | Radio buttons. |
| **Chart** | Candlestick / Line | Radio buttons; Candlestick is the default. |
| **Moving avg** | 50-day, 200-day | Two independent checkboxes, both off by default. |

There is **no API key** — data comes from Yahoo Finance via the `yfinance`
package. Any symbol Yahoo recognises works: `^`-prefixed indices (`^GSPC`,
`^FTSE`), suffixed international listings (`VOD.L`, `SAP.DE`), futures (`GC=F`),
FX and crypto pairs.

## Notes

- Quotes are only as fresh as the InkyPi refresh interval you set — avoid
  reading the figures as real-time.
- London-listed shares are quoted by Yahoo in pence (`GBp`); the plugin converts
  them to pounds (e.g. 74.20p → £0.74).
- The carousel position is stored in `carousel_state.json` in this folder,
  keyed by the exact stock list. Editing the list starts a fresh rotation.
  The file is safe to delete (rotation restarts from the first stock).
- The change shown in the header is measured from the first to the last point of
  the selected range, so it matches what the chart draws.
