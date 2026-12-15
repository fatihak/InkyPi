# Stock Tracker

An InkyPi plugin that shows an at-a-glance market overview — ticker, price in
local currency, percentage change, up/down direction and a trend sparkline — for
up to 12 instruments on a single e-ink screen.

Choose **6 tickers** (one column) or **12 tickers** (two columns) in the plugin
settings.

## Data source

Prices and price history come from **Yahoo Finance** (via the `yfinance`
library). Each screen refresh fetches a fresh quote, so the figures are only as
current as the InkyPi refresh interval you set for the plugin.

Quotes are shown in the instrument's own currency (`$`, `£`, `€`, `¥`, …);
London-listed shares that Yahoo reports in pence (`GBp`) are converted to pounds.

You can enter **any symbol Yahoo Finance recognises** — the list below only
controls what the fuzzy search box suggests, not what can be tracked.

## Chart range

A global **Chart range** option sets the window each sparkline covers, and the
price/percentage are taken from the first and last points of that window:

| Option | Yahoo period / interval |
|--------|-------------------------|
| Auto (best available) | `1d/5m` → `2d/15m` → `7d/30m` → `1mo/1d`, first that returns data |
| 1 day | `1d/5m` |
| 5 days | `5d/15m` |
| 1 month | `1mo/1d` |
| 3 months | `3mo/1d` |
| 6 months | `6mo/1d` |
| 1 year | `1y/1d` |

Every fixed choice keeps its own fallbacks (and Auto as a last resort) so a
weekend or market holiday doesn't leave an empty chart.

## Markets in the search library

The searchable library (`market_map.json`, built by `build_market_map.py`) holds
~7,500 symbols:

| Group | Count | Notes |
|-------|------:|-------|
| US equities | ~7,120 | NYSE, Nasdaq and NYSE American, pulled from the Nasdaq screener API at build time |
| STOXX Europe 600 | 209 | Curated major constituents (non-UK); UK names sit in the FTSE 100 group |
| FTSE 100 constituents | 87 | London `.L` symbols |
| US ETFs | 41 | see list below |
| UK / LSE ETFs | 8 | see list below |
| Indices | 6 | see list below |
| Commodities | 3 | Gold, Silver, Crude Oil futures |

### Indices

| Symbol | Index |
|--------|-------|
| `^GSPC` | S&P 500 |
| `^NDX` | Nasdaq 100 |
| `^FTSE` | FTSE 100 |
| `^GDAXI` | DAX 40 (Germany) |
| `^STOXX` | STOXX Europe 600 |
| `^STOXX50E` | Euro Stoxx 50 |

### Commodities (futures)

| Symbol | Contract |
|--------|----------|
| `GC=F` | Gold |
| `SI=F` | Silver |
| `CL=F` | Crude Oil |

### STOXX Europe 600 constituents

A curated set of 209 of the larger STOXX Europe 600 members, using each company's
Yahoo Finance local ticker. UK members are omitted here because they are already
covered by the FTSE 100 group. The full list lives in `build_market_map.py`
(`stoxx_600`).

| Country | Exchange (Yahoo suffix) | Count | Examples |
|---------|------------------------|------:|----------|
| France | Euronext Paris (`.PA`) | 32 | `MC.PA` LVMH, `OR.PA` L'Oréal, `TTE.PA` TotalEnergies |
| Germany | Xetra (`.DE`) | 35 | `SAP.DE`, `SIE.DE` Siemens, `ALV.DE` Allianz |
| Switzerland | SIX (`.SW`) | 22 | `NESN.SW` Nestlé, `RO.SW` Roche, `NOVN.SW` Novartis |
| Netherlands | Euronext Amsterdam (`.AS`) | 18 | `ASML.AS`, `PRX.AS` Prosus, `INGA.AS` ING |
| Spain | Bolsa de Madrid (`.MC`) | 14 | `ITX.MC` Inditex, `IBE.MC` Iberdrola, `SAN.MC` Santander |
| Italy | Borsa Italiana (`.MI`) | 18 | `ENEL.MI`, `RACE.MI` Ferrari, `UCG.MI` UniCredit |
| Sweden | Nasdaq Stockholm (`.ST`) | 19 | `ATCO-A.ST` Atlas Copco, `INVE-B.ST` Investor, `VOLV-B.ST` Volvo |
| Denmark | Nasdaq Copenhagen (`.CO`) | 11 | `NOVO-B.CO` Novo Nordisk, `DSV.CO`, `ORSTED.CO` Ørsted |
| Finland | Nasdaq Helsinki (`.HE`) | 10 | `NOKIA.HE`, `KNEBV.HE` KONE, `NESTE.HE` Neste |
| Norway | Oslo Børs (`.OL`) | 10 | `EQNR.OL` Equinor, `DNB.OL`, `MOWI.OL` Mowi |
| Belgium | Euronext Brussels (`.BR`) | 9 | `ABI.BR` AB InBev, `KBC.BR`, `UCB.BR` |
| Ireland | Euronext Dublin (`.IR`) | 3 | `KRZ.IR` Kerry Group, `RYA.IR` Ryanair, `KRX.IR` Kingspan |
| Austria | Wiener Börse (`.VI`) | 5 | `OMV.VI`, `EBS.VI` Erste Group, `VER.VI` Verbund |
| Portugal | Euronext Lisbon (`.LS`) | 3 | `EDP.LS`, `GALP.LS` Galp, `JMT.LS` Jerónimo Martins |

### UK / LSE ETFs

| Symbol | Fund |
|--------|------|
| `VWRP.L` | Vanguard FTSE All-World (Acc) |
| `VWRL.L` | Vanguard FTSE All-World (Dist) |
| `VUAG.L` | Vanguard S&P 500 (Acc) |
| `VUSA.L` | Vanguard S&P 500 (Dist) |
| `VUKG.L` | Vanguard FTSE 100 (Acc) |
| `VMID.L` | Vanguard FTSE 250 |
| `ISF.L` | iShares Core FTSE 100 |
| `EQQQ.L` | Invesco EQQQ Nasdaq-100 |

### US ETFs

**Broad market:** `SPY`, `VOO`, `IVV` (S&P 500) · `VTI` (Total US market) ·
`QQQ` (Nasdaq 100) · `DIA` (Dow Jones) · `IWM` (Russell 2000)

**Style & dividend:** `VUG` (Growth) · `VTV` (Value) · `SCHD`, `VYM` (Dividend)

**International:** `VXUS` (Total ex-US) · `VEA`, `EFA`, `IEFA` (Developed) ·
`VWO`, `EEM`, `IEMG` (Emerging)

**Bonds:** `AGG`, `BND` (Aggregate) · `TLT` (20y+ Treasuries) · `LQD`
(Investment grade) · `HYG` (High yield)

**Sector SPDRs:** `XLK` Technology · `XLF` Financials · `XLE` Energy ·
`XLV` Health Care · `XLY` Consumer Discretionary · `XLP` Consumer Staples ·
`XLI` Industrials · `XLU` Utilities · `XLB` Materials · `XLRE` Real Estate ·
`XLC` Communication Services

**Thematic & commodity:** `VNQ` (Real estate) · `GLD`, `IAU` (Gold) · `SLV`
(Silver) · `ARKK` (ARK Innovation) · `SMH`, `SOXX` (Semiconductors)

## Rebuilding the search library

`market_map.json` is generated on first run if missing. To refresh it (e.g. to
pick up new US listings), delete the file and restart, or run:

```
python build_market_map.py
```

The US equity portion needs network access to the Nasdaq screener API; the rest
of the list is defined statically in the script.
