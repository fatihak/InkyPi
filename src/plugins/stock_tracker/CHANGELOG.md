# Stock Tracker — Changelog

## 1.0.2

- Frame margin reduced from 1.5% to 1% on every side (8px left/right, 5px
  top/bottom at 800×480).

## 1.0.1

- 1.5% white margin on every side of the image (12px left/right, 7px top/bottom
  at 800×480) so the layout isn't hidden under the photo-frame bezel.
- Company name font one size larger (16 → 17px in the 6-ticker layout,
  14 → 15px in the 12-ticker layout).

## 1.0.0

First stable release.

- Multi-ticker settings form with fuzzy search over a ~7,500-symbol market map
  (US equities, 209 curated STOXX Europe 600 constituents, US ETFs, UK ETFs,
  FTSE 100, and major indices/commodities).
- Quotes and price history from Yahoo Finance (`yfinance`), refreshed each time
  the screen updates.
- Global **Chart range** option (Auto / 1d / 5d / 1mo / 3mo / 6mo / 1y) that sets
  the sparkline window and the reference points for the percentage change, each
  choice with its own fallbacks.
- Local-currency prices: `$`, `£`, `€`, `¥`, etc., with London pence (`GBp`)
  converted to pounds.
- Per-row layout: ticker, price, percentage change and an up/down triangle on a
  single aligned line, company name below, and a trend sparkline.
- Two layout options: **6 tickers** (1 column) or **12 tickers** (2 columns);
  the 2-column cells carry a compact sparkline. Each ticker keeps its own slot,
  so a blank row holds its place (e.g. to start the second column on a fresh
  row); trailing blank rows are ignored.
- Default selection: column 1 — S&P 500, Nasdaq 100, FTSE 100, STOXX Europe 600,
  Gold, Silver; column 2 — Amazon, NVIDIA, Alphabet, Meta, Apple, Microsoft.
- Fonts loaded from the bundled `fonts/` folder, BBC Reith Sans by default with
  Arial and DejaVu fallbacks.
- Last-used selection and layout are remembered so the form pre-fills even when
  the plugin has not been saved to a playlist.
