"""Stock Heatmap plugin for InkyPi.

Renders a Trading 212 portfolio as a proportional treemap on the e-ink display:
each holding is a tile whose **area** is the position's share of total invested
value and whose **colour** is its daily price change (pale -> strong green up,
pale -> strong red down, white with a black outline when flat or no data). Each tile's percentage is also drawn as a small
up/down triangle plus the signed change, in green or red so direction reads at
a glance even where the tile's own colour is only faintly tinted.

Data sources
------------
* **Trading 212 API** (``https://docs.trading212.com/api``) supplies the current
  holdings, their market value and their live ``currentPrice``. Both API
  generations are handled: the current ``GET /equity/positions`` (``instrument``
  / ``walletImpact`` shape, HTTP Basic auth with ``KEY:SECRET``) and the legacy
  ``GET /equity/portfolio`` (flat shape, raw ``Authorization: <token>``). The
  auth scheme is picked from whether the stored secret contains a ``:``.
* **Local price history** (``price_history.json`` in this folder) - the plugin
  records every holding's ``currentPrice`` on each render, keyed by date. The
  daily change is that price versus the most recent snapshot from an earlier
  day. This uses Trading 212's own prices, so it matches the app.
* **Yahoo Finance** (bootstrap only) - a holding with no usable prior snapshot
  (first render, new position, stale gap) gets its last-session change from
  Yahoo's public chart endpoint, and an equivalent "yesterday" price is seeded
  into the local history so Trading 212 prices take over from the next render.

The API key is stored in the repo-root ``.env`` as ``STOCK_HEATMAP_SECRET`` and
is entered through the InkyPi **API Keys** page.
"""

import os
import json
import time
import math
import base64
import logging
from datetime import datetime, date

import requests
import random

from PIL import Image, ImageChops, ImageDraw, ImageFont

from plugins.base_plugin.base_plugin import BasePlugin

__version__ = "1.8.2"

logger = logging.getLogger(__name__)

# Absolute paths so file operations work regardless of the process working dir.
PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))
FONTS_DIR = os.path.join(PLUGIN_DIR, "fonts")
LAST_SETTINGS_PATH = os.path.join(PLUGIN_DIR, "last_settings.json")
INSTRUMENTS_CACHE_PATH = os.path.join(PLUGIN_DIR, "instruments_cache.json")
PRICE_HISTORY_PATH = os.path.join(PLUGIN_DIR, "price_history.json")

ENV_KEY = "STOCK_HEATMAP_SECRET"

INSTRUMENTS_TTL = 24 * 60 * 60   # metadata/instruments is rate-limited to 1 req / 50 s
HISTORY_KEEP_DAYS = 400          # dates retained in price_history.json
STALE_AFTER_DAYS = 5            # a prior snapshot older than this is not a "daily" reference
MAX_PLAUSIBLE_DAILY_PCT = 50.0   # a |change| beyond this in one day is treated as bad data,
                                 # not a real move (a stock split, a Trading 212 currency-unit
                                 # glitch between snapshots, or a stale ticker key reused by a
                                 # different instrument) - see _period_change

# The heatmap shows the daily price change only, from locally recorded prices.
# Weekly / monthly / yearly can be re-added by keeping a longer `price_history`
# and picking an older snapshot (see `_period_change`'s `lookback_days`) plus
# restoring the Period dropdown in settings.html.
PERIODS = {
    "daily": {"label": "Daily", "lookback_days": 1},
}
DEFAULT_PERIOD = "daily"

CURRENCY_SYMBOLS = {
    "USD": "$", "GBP": "£", "GBX": "£", "EUR": "€", "JPY": "¥", "CNY": "¥",
    "CHF": "CHF ", "CAD": "C$", "AUD": "A$", "NZD": "NZ$", "HKD": "HK$",
}

# --- E-ink palette ------------------------------------------------------------
# The 7.3" Waveshare panels only have a handful of pure inks (black, white,
# red, green, yellow, blue, + orange on the 7-colour ACeP); the driver
# Floyd-Steinberg-dithers anything else out of them. Muted/pale colours came out
# as orange/pink/blue speckle, so everything here is drawn in EXACT ink colours.
# Graded shades are a fine, irregular grain of ONE ink + white (`_fill_grain`:
# noise-perturbed error diffusion) - never mixed with another ink, and not the
# regular grid of 1.6.0's ordered dots, which read as a checkerboard. Text is
# drawn without anti-aliasing (`draw.fontmode = "1"`) for the same reason.
INK_BLACK = (0, 0, 0)
INK_WHITE = (255, 255, 255)
INK_RED = (255, 0, 0)
INK_GREEN = (0, 255, 0)
INK_YELLOW = (255, 255, 0)

BG = INK_WHITE
HEADER_BG = INK_BLACK             # solid black header bar
HEADER_TEXT = INK_WHITE
# Tiles are white boxes with a black outline by default (flat / no data /
# OTHERS); a move on the day fills the box with a red or green grain whose
# ink coverage grows with the size of the move (redder the bigger the fall,
# greener the bigger the rise). Coverage tops out below 100% so the colours
# are a little dulled rather than full-strength ink. Tile text is black, except
# white on the strongest tiles (coverage >= TILE_WHITE_TEXT_FROM).
TILE_OTHERS = INK_WHITE           # the grouped "OTHERS" tile
TILE_OUTLINE = INK_BLACK          # every tile's border
TILE_TEXT = INK_BLACK
TILE_TEXT_ON_STRONG = INK_WHITE
TILE_WHITE_TEXT_FROM = 0.90       # coverage from which text is white (~ +-4.5% at cap 6)
TILE_MIN_COVER = 0.72             # ink coverage for the smallest move
TILE_MAX_COVER = 0.96             # ink coverage at +-cap (just short of solid)
DEFAULT_CAP = 6.0                 # % change that maps to TILE_MAX_COVER
GRAIN_NOISE = 16                  # +- grey levels of noise that break up dither regularity
# Coverage is kept in the 72-96% band on purpose: around 40-70% half the
# pixels are white and the grain reads as speckle; from ~75% up it reads as a
# colour with a light sprinkle (compared on a coverage x noise test sheet).
OTHERS_FRACTION = 0.25            # smallest holdings summing to 25 % of portfolio value are grouped

# --- CNN Fear & Greed gauge (drawn inside the OTHERS tile) --------------------
# CNN's five zones, as (upper bound on the 0-100 scale, rating key, caption).
FG_ZONES = [
    (25.0, "extreme fear", "EXTREME FEAR"),
    (45.0, "fear", "FEAR"),
    (55.0, "neutral", "NEUTRAL"),
    (75.0, "greed", "GREED"),
    (100.01, "extreme greed", "EXTREME GREED"),
]
# (ink, coverage) per zone - graded like the tiles: the more extreme, the
# stronger the ink. Pure panel inks only (no orange: the user wants red across
# the board). Neutral is yellow rather than CNN's grey.
FG_ZONE_COLOURS = {
    "extreme fear": (INK_RED, TILE_MAX_COVER),
    "fear": (INK_RED, TILE_MIN_COVER),
    "neutral": (INK_YELLOW, TILE_MAX_COVER),
    "greed": (INK_GREEN, TILE_MIN_COVER),
    "extreme greed": (INK_GREEN, TILE_MAX_COVER),
}
# Rating caption colour (yellow text would be unreadable on white).
FG_CAPTION_COLOURS = {
    "extreme fear": INK_RED, "fear": INK_RED, "neutral": INK_BLACK,
    "greed": INK_GREEN, "extreme greed": INK_GREEN,
}

HEADER_H = 62
# Blank white margin on every side, as a fraction of width/height, so nothing
# sits under the bezel of the physical photo frame (same as stock_tracker).
FRAME_INSET = 0.01
TILE_GAP = 3

_FONT_CACHE = {}


def _load_font(size, bold=False):
    """Loads a TrueType font at ``size`` px, preferring the bundled ``fonts/``
    folder, then common system fonts, and only as a last resort Pillow's
    fixed-size bitmap font (which ignores ``size`` - a warning is logged)."""
    key = (int(size), bool(bold))
    cached = _FONT_CACHE.get(key)
    if cached is not None:
        return cached

    if bold:
        bundled = ["BBCReithSans_Bd.ttf", "ARIALBD.TTF", "ARIAL.TTF"]
        system = ["arialbd.ttf", "DejaVuSans-Bold.ttf"]
    else:
        bundled = ["BBCReithSans_Rg.ttf", "ARIAL.TTF"]
        system = ["arial.ttf", "DejaVuSans.ttf"]

    font = None
    for name in bundled:
        try:
            font = ImageFont.truetype(os.path.join(FONTS_DIR, name), int(size))
            break
        except (OSError, IOError):
            continue
    if font is None:
        for name in system:
            try:
                font = ImageFont.truetype(name, int(size))
                break
            except (OSError, IOError):
                continue
    if font is None:
        logger.warning("[StockHeatmap] No TrueType font available; using Pillow's "
                       "fixed-size bitmap font (requested size %s ignored).", size)
        font = ImageFont.load_default()

    _FONT_CACHE[key] = font
    return font


def _change_fill(pct, cap):
    """``(ink, coverage)`` for a tile, or ``None`` (plain white) for no data or
    an exactly flat day: green up / red down, coverage from ``TILE_MIN_COVER``
    for a tiny move up to ``TILE_MAX_COVER`` at ``cap`` percent."""
    if pct is None or round(pct, 2) == 0:
        return None
    t = min(1.0, abs(pct) / cap) if cap else 1.0
    cover = TILE_MIN_COVER + (TILE_MAX_COVER - TILE_MIN_COVER) * t
    return (INK_GREEN if pct > 0 else INK_RED), cover


_NOISE_CACHE = {}


def _noise_canvas(size):
    """Fixed-seed uniform noise ('L', centred on 128) for the whole canvas, so
    the grain is irregular but identical between renders of the same data
    (a changing image would defeat any refresh-skip-on-same-image logic)."""
    img = _NOISE_CACHE.get(size)
    if img is None:
        rng = random.Random(212)
        tile = Image.new("L", (128, 128))
        tile.putdata([128 + rng.randint(-GRAIN_NOISE, GRAIN_NOISE) for _ in range(128 * 128)])
        img = Image.new("L", size)
        for y in range(0, size[1], 128):
            for x in range(0, size[0], 128):
                img.paste(tile, (x, y))
        _NOISE_CACHE[size] = img
    return img


def _fill_grain(image, bbox, ink, cover, shape):
    """Fill a shape with a fine irregular grain of ``ink`` + white at roughly
    ``cover`` ink coverage (1.0 = solid). ``shape(mask_draw, ox, oy)`` draws the
    shape in 255 on an 'L' mask whose origin is canvas ``(ox, oy)``.

    Error diffusion (Pillow's ``convert('1')``, Floyd-Steinberg) of a flat grey
    on its own falls into regular patterns - a checkerboard at 50% - so fixed
    noise is added first to break them up into grain."""
    x0, y0 = max(0, int(math.floor(bbox[0]))), max(0, int(math.floor(bbox[1])))
    x1 = min(image.width, int(math.ceil(bbox[2])) + 1)
    y1 = min(image.height, int(math.ceil(bbox[3])) + 1)
    w, h = x1 - x0, y1 - y0
    if w <= 0 or h <= 0:
        return
    shape_mask = Image.new("L", (w, h), 0)
    shape(ImageDraw.Draw(shape_mask), x0, y0)
    if cover >= 1.0:
        ink_mask = shape_mask
    else:
        grey = Image.new("L", (w, h), int(round(255 * (1.0 - cover))))
        noise = _noise_canvas(image.size).crop((x0, y0, x1, y1))
        dots = ImageChops.add(grey, noise, offset=-128).convert("1")   # 0 = ink
        ink_mask = ImageChops.multiply(shape_mask, dots.point(lambda v: 255 - v).convert("L"))
    image.paste(Image.new("RGB", (w, h), ink), (x0, y0), ink_mask)


def _snap_to_inks(image):
    """Map every pixel to the nearest exact ink, *without* dithering, so the
    panel driver's own dithering has nothing left to do (catches any stray
    anti-aliased pixels, e.g. from text strokes)."""
    inks = [INK_BLACK, INK_WHITE, INK_RED, INK_GREEN, INK_YELLOW]
    pal = Image.new("P", (1, 1))
    flat = [c for ink in inks for c in ink]
    pal.putpalette(flat + flat[:3] * (256 - len(inks)))
    return image.quantize(palette=pal, dither=Image.Dither.NONE).convert("RGB")


def _draw_arrow(draw, x, top, size, colour, is_up):
    """Small up/down triangle, independent of the bundled fonts (BBC Reith Sans
    has no ▲/▼ glyphs - see stock_tracker's ``_draw_arrow``, which this mirrors)."""
    if is_up:
        pts = [(x, top + size), (x + size, top + size), (x + size / 2, top)]
    else:
        pts = [(x, top), (x + size, top), (x + size / 2, top + size)]
    draw.polygon(pts, fill=colour)


def _format_value(amount, code):
    code = (code or "").upper()
    sym = CURRENCY_SYMBOLS.get(code, "")
    body = f"{amount:,.0f}" if abs(amount) >= 1000 else f"{amount:,.2f}"
    return f"{sym}{body}" if sym else (f"{body} {code}".strip())


def _display_ticker(t212_ticker):
    """Bare symbol as Trading 212 shows it: ``AAPL_US_EQ`` -> ``AAPL``,
    ``SSLNl_EQ`` -> ``SSLN`` (the trailing lowercase exchange letter is dropped)."""
    if not t212_ticker:
        return "?"
    base = t212_ticker.split("_", 1)[0]
    trimmed = base.rstrip("abcdefghijklmnopqrstuvwxyz")
    return (trimmed or base).upper()


# --------------------------------------------------------------------------- #
# Trading 212 client
# --------------------------------------------------------------------------- #

def _t212_base(environment):
    host = "demo" if environment == "demo" else "live"
    return f"https://{host}.trading212.com/api/v0"


def _t212_headers(secret):
    secret = (secret or "").strip()
    if ":" in secret:
        token = base64.b64encode(secret.encode("utf-8")).decode("ascii")
        auth = f"Basic {token}"
    else:
        auth = secret
    return {"Authorization": auth, "User-Agent": "InkyPi-StockHeatmap/1.0"}


def _t212_get(base, path, secret, timeout=20):
    """GET with one short retry on HTTP 429."""
    url = base + path
    headers = _t212_headers(secret)
    resp = None
    for attempt in range(2):
        resp = requests.get(url, headers=headers, timeout=timeout)
        if resp.status_code == 429 and attempt == 0:
            time.sleep(2.0)
            continue
        break
    return resp


def _normalise_positions(raw):
    """Flatten either API generation's position list into a common shape."""
    out = []
    if not isinstance(raw, list):
        return out
    for it in raw:
        if not isinstance(it, dict):
            continue
        inst = it.get("instrument")
        if isinstance(inst, dict):
            # Current API: prices in instrument currency, walletImpact in account currency.
            wi = it.get("walletImpact") or {}
            qty = float(it.get("quantity") or 0)
            price = float(it.get("currentPrice") or 0)
            mv = wi.get("currentValue")
            mv = float(mv) if mv is not None else qty * price
            cost = wi.get("totalCost")
            pl = wi.get("unrealizedProfitLoss")
            pl_pct = (100.0 * float(pl) / float(cost)) if (pl is not None and cost) else None
            out.append({
                "ticker": inst.get("ticker", ""),
                "name": inst.get("name") or inst.get("shortName") or "",
                "isin": inst.get("isin", ""),
                "currency": inst.get("currency", ""),
                "current_price": price,
                "market_value": mv,
                "value_currency": wi.get("currency", ""),
                "lifetime_pl_pct": pl_pct,
            })
        elif "ticker" in it:
            # Legacy API: no per-position market value, no FX rate -> value is in
            # the instrument's own currency (fine for relative sizing within a
            # single-currency account; documented in the README).
            qty = float(it.get("quantity") or 0)
            price = float(it.get("currentPrice") or 0)
            avg = float(it.get("averagePrice") or 0)
            ppl = it.get("ppl")
            cost = qty * avg
            pl_pct = (100.0 * float(ppl) / cost) if (ppl is not None and cost) else None
            out.append({
                "ticker": it.get("ticker", ""),
                "name": "",
                "isin": "",
                "currency": "",
                "current_price": price,
                "market_value": qty * price,
                "value_currency": "",
                "lifetime_pl_pct": pl_pct,
            })
    return out


def _fetch_positions(base, secret):
    """Try the current endpoint, then the legacy one. Raises on total failure."""
    attempts = []
    saw_401 = False
    for path in ("/equity/positions", "/equity/portfolio"):
        try:
            resp = _t212_get(base, path, secret)
        except Exception as e:  # network error
            attempts.append(f"{path}: {e}")
            continue
        if resp.status_code == 200:
            try:
                positions = _normalise_positions(resp.json())
            except ValueError:
                attempts.append(f"{path}: non-JSON response")
                continue
            logger.info("[StockHeatmap] positions via %s (%d holdings)", path, len(positions))
            return positions
        body = (resp.text or "").strip().replace("\n", " ")[:160]
        attempts.append(f"{path}: HTTP {resp.status_code} {body}".strip())
        saw_401 = saw_401 or resp.status_code in (401, 403)

    detail = " | ".join(attempts)
    logger.error("[StockHeatmap] positions request failed: %s", detail)
    hint = ""
    if saw_401:
        env = "demo" if "demo." in base else "live"
        colon = ":" in (secret or "")
        hint = (" - Trading 212 rejected the key (401). Check: (1) the Account "
                f"setting matches where the key was created (currently '{env}'); "
                "(2) you entered BOTH parts as KEY:SECRET"
                + ("" if colon else " - the stored value has no ':' so only a key "
                   "was entered") + ".")
    raise RuntimeError(f"Trading 212 positions request failed ({detail}){hint}")


def _load_instruments(base, secret):
    """ticker -> {name, shortName, isin, currency, type}, cached on disk ~24 h.

    A miss or an error is non-fatal - holdings then fall back to their raw
    ticker for the display name.
    """
    try:
        if os.path.exists(INSTRUMENTS_CACHE_PATH):
            if time.time() - os.path.getmtime(INSTRUMENTS_CACHE_PATH) < INSTRUMENTS_TTL:
                with open(INSTRUMENTS_CACHE_PATH, "r", encoding="utf-8") as f:
                    return json.load(f)
    except Exception as e:
        logger.debug("[StockHeatmap] instruments cache read failed: %s", e)

    try:
        resp = _t212_get(base, "/equity/metadata/instruments", secret, timeout=45)
        if resp.status_code == 200:
            index = {}
            for it in resp.json():
                if isinstance(it, dict) and it.get("ticker"):
                    index[it["ticker"]] = {
                        "name": it.get("name", ""),
                        "shortName": it.get("shortName", ""),
                        "isin": it.get("isin", ""),
                        "currency": it.get("currencyCode", ""),
                        "type": it.get("type", ""),
                    }
            try:
                with open(INSTRUMENTS_CACHE_PATH, "w", encoding="utf-8") as f:
                    json.dump(index, f)
            except Exception as e:
                logger.debug("[StockHeatmap] instruments cache write failed: %s", e)
            return index
        logger.warning("[StockHeatmap] instruments metadata HTTP %s", resp.status_code)
    except Exception as e:
        logger.warning("[StockHeatmap] instruments metadata fetch failed: %s", e)

    try:  # a stale cache still beats nothing
        with open(INSTRUMENTS_CACHE_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


# --------------------------------------------------------------------------- #
# Local price history  (price_history.json: {"YYYY-MM-DD": {ticker: price}})
# --------------------------------------------------------------------------- #

def _load_price_history():
    try:
        with open(PRICE_HISTORY_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_price_history(history):
    for old in sorted(history)[:-HISTORY_KEEP_DAYS]:
        history.pop(old, None)
    try:
        with open(PRICE_HISTORY_PATH, "w", encoding="utf-8") as f:
            json.dump(history, f)
    except Exception as e:
        logger.debug("[StockHeatmap] price history write failed: %s", e)


def _record_snapshot(history, holdings, today):
    """Overwrite today's snapshot with the current prices of every holding."""
    snap = dict(history.get(today, {}))
    for h in holdings:
        price = h.get("current_price")
        if price and price > 0:
            snap[h["ticker"]] = price
    history[today] = snap


def _period_change(history, ticker, current_price, today, lookback_days=1):
    """Percentage change of ``current_price`` against the most recent stored
    price on a date at least ``lookback_days`` before ``today``.

    ``None`` when there is no usable prior snapshot (first run, a newly-opened
    position, or the last snapshot is older than ``STALE_AFTER_DAYS``), or when
    the computed change is beyond ``MAX_PLAUSIBLE_DAILY_PCT`` - a real equity
    essentially never moves that much in one day, so a figure like "+402%" is
    bad data (most likely a stock split, since Trading 212 prices aren't
    split-adjusted retroactively in our own history; a day where the API
    briefly reported the price in a different unit is another candidate) -
    showing nothing is better than showing a number that can't be real.
    """
    if not current_price or current_price <= 0:
        return None

    today_iso = today.isoformat()
    cutoff = (today.toordinal() - lookback_days)
    prev_iso, prev_price = None, None
    for d in sorted(history):                 # ascending -> keep the latest match
        if d >= today_iso:
            break
        try:
            if date.fromisoformat(d).toordinal() > cutoff:
                continue
        except ValueError:
            continue
        price = history[d].get(ticker)
        if price and price > 0:
            prev_iso, prev_price = d, price

    if prev_price is None:
        return None
    try:
        if (today - date.fromisoformat(prev_iso)).days > STALE_AFTER_DAYS:
            return None
    except ValueError:
        return None

    pct = (current_price - prev_price) / prev_price * 100.0
    if abs(pct) > MAX_PLAUSIBLE_DAILY_PCT:
        logger.warning(
            "[StockHeatmap] %s: implausible daily change %.2f%% (prev %.4g on %s, "
            "now %.4g) - treating as bad data, showing no change",
            ticker, pct, prev_price, prev_iso, current_price)
        return None
    return pct


# --------------------------------------------------------------------------- #
# Yahoo Finance bootstrap  (only for holdings with no usable local snapshot)
# --------------------------------------------------------------------------- #

YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{}"
YAHOO_SEARCH_URL = "https://query1.finance.yahoo.com/v1/finance/search"
YAHOO_HEADERS = {"User-Agent": "Mozilla/5.0 (InkyPi-StockHeatmap)"}
YAHOO_WORKERS = 8
YAHOO_TIMEOUT = 8
# Trading 212's trailing lowercase exchange letter -> Yahoo symbol suffix.
T212_EXCHANGE_SUFFIX = {
    "l": ".L", "d": ".DE", "p": ".PA", "a": ".AS", "e": ".MC", "m": ".MI",
    "s": ".SW", "b": ".BR",
}
# Tickers Yahoo couldn't resolve today - not retried until the date changes,
# so a holding Yahoo doesn't know about can't slow down every render.
_YAHOO_MISSES = {"date": None, "tickers": set()}


def _yahoo_symbol(t212_ticker):
    """Best-guess Yahoo symbol for a Trading 212 ticker, or ``None``:
    ``AAPL_US_EQ`` -> ``AAPL``, ``AZNl_EQ`` -> ``AZN.L``, ``RHMd_EQ`` -> ``RHM.DE``,
    ``MOG/B_US_EQ`` -> ``MOG-B``, ``SHOP_CA_EQ`` -> ``SHOP.TO``."""
    if not t212_ticker or "_" not in t212_ticker:
        return None
    base, rest = t212_ticker.split("_", 1)
    rest = rest.lstrip("_")                  # T212 sometimes has "AVAV__US_EQ"
    if rest == "US_EQ":
        sym, suffix = base, ""
    elif rest == "CA_EQ":
        sym, suffix = base, ".TO"
    elif rest == "EQ" and base and base[-1] in T212_EXCHANGE_SUFFIX:
        sym, suffix = base[:-1], T212_EXCHANGE_SUFFIX[base[-1]]
    else:
        return None
    sym = sym.replace("/", "-").replace(".", "-").upper()
    return (sym + suffix) if sym else None


def _yahoo_day_change(symbol):
    """Last session's % change from Yahoo's own price vs previous close (both
    in Yahoo's units, so GBp/GBP etc. can't skew it), or ``None``."""
    resp = requests.get(YAHOO_CHART_URL.format(symbol),
                        params={"range": "1d", "interval": "1d"},
                        headers=YAHOO_HEADERS, timeout=YAHOO_TIMEOUT)
    if not resp.ok:
        return None
    result = (resp.json().get("chart") or {}).get("result") or []
    meta = result[0].get("meta", {}) if result else {}
    price = meta.get("regularMarketPrice")
    prev = meta.get("chartPreviousClose") or meta.get("previousClose")
    if not price or not prev or prev <= 0:
        return None
    return (float(price) - float(prev)) / float(prev) * 100.0


def _yahoo_symbol_for_isin(isin):
    resp = requests.get(YAHOO_SEARCH_URL,
                        params={"q": isin, "quotesCount": 1, "newsCount": 0},
                        headers=YAHOO_HEADERS, timeout=YAHOO_TIMEOUT)
    if not resp.ok:
        return None
    quotes = resp.json().get("quotes") or []
    return quotes[0].get("symbol") if quotes else None


def _yahoo_lookup(holding):
    """``(ticker, pct)`` for one holding; ``pct`` is ``None`` on any failure."""
    ticker = holding["ticker"]
    try:
        sym = _yahoo_symbol(ticker)
        pct = _yahoo_day_change(sym) if sym else None
        if pct is None and holding.get("isin"):
            alt = _yahoo_symbol_for_isin(holding["isin"])
            if alt and alt != sym:
                pct = _yahoo_day_change(alt)
        return ticker, pct
    except Exception as e:
        logger.debug("[StockHeatmap] Yahoo lookup failed for %s: %s", ticker, e)
        return ticker, None


def _bootstrap_from_yahoo(history, holdings, today):
    """Fill in the daily change for holdings that have no usable local
    snapshot (first run, a new position, a stale gap) from Yahoo Finance.

    Yahoo is used only for the *percentage*; the reference stored is derived
    from Trading 212's own current price (``current / (1 + pct)``) and written
    under yesterday's date, so later renders keep comparing Trading 212 prices
    with Trading 212 prices and Yahoo is not asked again. Returns the number of
    holdings filled. Never raises.
    """
    if _YAHOO_MISSES["date"] != today:
        _YAHOO_MISSES["date"], _YAHOO_MISSES["tickers"] = today, set()
    todo = [h for h in holdings
            if h.get("pct") is None and h.get("current_price")
            and h["ticker"] not in _YAHOO_MISSES["tickers"]]
    if not todo:
        return 0

    from concurrent.futures import ThreadPoolExecutor
    try:
        with ThreadPoolExecutor(max_workers=YAHOO_WORKERS) as pool:
            results = dict(pool.map(_yahoo_lookup, todo))
    except Exception as e:
        logger.warning("[StockHeatmap] Yahoo bootstrap failed: %s", e)
        return 0

    yesterday = date.fromordinal(today.toordinal() - 1).isoformat()
    seed = history.setdefault(yesterday, {})
    filled = 0
    for h in todo:
        pct = results.get(h["ticker"])
        if pct is None or abs(pct) > MAX_PLAUSIBLE_DAILY_PCT:
            _YAHOO_MISSES["tickers"].add(h["ticker"])
            continue
        h["pct"] = pct
        seed[h["ticker"]] = h["current_price"] / (1.0 + pct / 100.0)
        filled += 1
    if not seed:
        history.pop(yesterday, None)
    logger.info("[StockHeatmap] Yahoo bootstrap: %d of %d holdings filled", filled, len(todo))
    return filled


# --------------------------------------------------------------------------- #
# Squarified treemap  (port of the canonical `squarify` algorithm,
# Bruls, Huizing & van Wijk 2000)
# --------------------------------------------------------------------------- #

def _sq_layout_row(sizes, x, y, dy):
    width = sum(sizes) / dy
    rects, cy = [], y
    for s in sizes:
        rects.append((x, cy, x + width, cy + s / width))
        cy += s / width
    return rects


def _sq_layout_col(sizes, x, y, dx):
    height = sum(sizes) / dx
    rects, cx = [], x
    for s in sizes:
        rects.append((cx, y, cx + s / height, y + height))
        cx += s / height
    return rects


def _sq_layout(sizes, x, y, dx, dy):
    return _sq_layout_row(sizes, x, y, dy) if dx >= dy else _sq_layout_col(sizes, x, y, dx)


def _sq_leftover(sizes, x, y, dx, dy):
    covered = sum(sizes)
    if dx >= dy:
        width = covered / dy
        return x + width, y, dx - width, dy
    height = covered / dx
    return x, y + height, dx, dy - height


def _sq_worst(sizes, x, y, dx, dy):
    ratios = []
    for (rx0, ry0, rx1, ry1) in _sq_layout(sizes, x, y, dx, dy):
        w, h = rx1 - rx0, ry1 - ry0
        if w <= 0 or h <= 0:
            return float("inf")
        ratios.append(max(w / h, h / w))
    return max(ratios) if ratios else float("inf")


def _squarify(sizes, x, y, dx, dy):
    sizes = [float(s) for s in sizes if s > 0]
    if not sizes:
        return []
    if len(sizes) == 1:
        return _sq_layout(sizes, x, y, dx, dy)

    i = 1
    while i < len(sizes) and _sq_worst(sizes[:i], x, y, dx, dy) >= _sq_worst(sizes[:i + 1], x, y, dx, dy):
        i += 1
    current, remaining = sizes[:i], sizes[i:]
    lx, ly, ldx, ldy = _sq_leftover(current, x, y, dx, dy)
    return _sq_layout(current, x, y, dx, dy) + _squarify(remaining, lx, ly, ldx, ldy)


def _squarify_normalised(values, x, y, dx, dy):
    total = sum(v for v in values if v > 0)
    if total <= 0 or dx <= 0 or dy <= 0:
        return []
    scale = (dx * dy) / total
    return _squarify([v * scale for v in values], x, y, dx, dy)


def _split_others(holdings, fraction=OTHERS_FRACTION):
    """Group the smallest holdings that together make up ``fraction`` of the
    portfolio's total value (``quantity * price`` per position) into one 'OTHERS'
    pseudo-holding. Returns ``(kept, others_or_None)``; ``holdings`` must already
    be sorted by ``market_value`` descending."""
    total = sum(h["market_value"] for h in holdings)
    if total <= 0:
        return holdings, None

    # Walk from the smallest holding up, grouping while the running total stays
    # within ``fraction`` of the portfolio value (so OTHERS never exceeds it).
    target = total * fraction
    acc = 0.0
    split_idx = len(holdings)  # first (largest) holding that falls into OTHERS
    for i in range(len(holdings) - 1, -1, -1):
        if acc + holdings[i]["market_value"] > target:
            break
        acc += holdings[i]["market_value"]
        split_idx = i

    n_others = len(holdings) - split_idx
    if n_others < 3 or split_idx < 3:
        return holdings, None
    kept = holdings[:split_idx]
    tail = holdings[split_idx:]
    others = {
        "display": "OTHERS",
        "is_others": True,
        "count": len(tail),
        "market_value": sum(h["market_value"] for h in tail),
        "pct": None,
        "muted": True,
    }
    return kept, others


def _fetch_fear_greed():
    """CNN Fear & Greed index as ``(value, rating_key, caption)`` or ``None``.

    Optional and best-effort: it needs the ``fear-and-greed`` package plus
    network access. Any failure returns ``None`` and the OTHERS tile falls back
    to its plain "N holdings" rendering. The import is deferred to here (rather
    than module scope) because ``fear_and_greed`` installs a process-wide
    ``requests_cache`` on import - confining that to an actual gauge render.
    """
    try:
        import fear_and_greed
    except Exception as e:  # package (or its deps) not installed
        logger.info("[StockHeatmap] fear-and-greed unavailable (%s); OTHERS gauge skipped", e)
        return None
    try:
        idx = fear_and_greed.get()
        value = max(0.0, min(100.0, float(idx.value)))
        rating = str(getattr(idx, "description", "") or "").strip().lower()
        caption = ""
        for hi, key, cap in FG_ZONES:
            if rating == key or (rating not in FG_ZONE_COLOURS and value < hi):
                rating, caption = key, cap
                break
        if not caption:  # rating was an unknown string and value fell through
            rating, caption = FG_ZONES[-1][1], FG_ZONES[-1][2]
        logger.info("[StockHeatmap] fear & greed %.0f (%s)", value, rating)
        return (value, rating, caption)
    except Exception as e:
        logger.warning("[StockHeatmap] fear & greed fetch failed: %s", e)
        return None


def _layout_tiles(kept, others, ax, ay, aw, ah):
    """Squarified rects for ``kept``; if ``others`` is given it is pinned to a
    rectangle in the bottom-right corner and the rest of the area is tiled
    around it. Returns a list of ``(item, (x0, y0, x1, y1))``."""
    if not others:
        rects = _squarify_normalised([h["market_value"] for h in kept], ax, ay, aw, ah)
        return list(zip(kept, rects))

    kept_val = sum(h["market_value"] for h in kept) or 1.0
    ofrac = min(0.35, max(0.04, others["market_value"] / (kept_val + others["market_value"])))

    full = aw * ah
    ow = min(aw * 0.5, max(96.0, (ofrac * full) ** 0.5 * 1.15))
    oh = min(ah * 0.5, max(64.0, ofrac * full / ow))
    others_rect = (ax + aw - ow, ay + ah - oh, ax + aw, ay + ah)

    # Region A = full-width band above the OTHERS block; Region B = the strip to
    # its left. Assign holdings largest-first to A up to its area share, rest to B.
    a_w, a_h = aw, ah - oh
    b_w, b_h = aw - ow, oh
    area_a, area_b = a_w * a_h, max(0.0, b_w) * b_h
    target_a = kept_val * (area_a / (area_a + area_b)) if (area_a + area_b) else kept_val

    list_a, list_b, acc = [], [], 0.0
    for h in kept:
        if acc < target_a or not list_a:
            list_a.append(h)
            acc += h["market_value"]
        else:
            list_b.append(h)
    if not list_b and len(list_a) >= 2:  # keep region B filled so no gap is left
        cut = max(1, len(list_a) // 3)
        list_a, list_b = list_a[:-cut], list_a[-cut:]

    placed = list(zip(list_a, _squarify_normalised(
        [h["market_value"] for h in list_a], ax, ay, a_w, a_h)))
    if list_b and b_w > 10:
        placed += list(zip(list_b, _squarify_normalised(
            [h["market_value"] for h in list_b], ax, ay + a_h, b_w, b_h)))
    placed.append((others, others_rect))
    return placed


# --------------------------------------------------------------------------- #
# Plugin
# --------------------------------------------------------------------------- #

class StockHeatmap(BasePlugin):
    """Trading 212 portfolio exposure heatmap for InkyPi."""

    # ---- settings ------------------------------------------------------- #

    def generate_settings_template(self):
        template_params = super().generate_settings_template()

        last = {}
        try:
            if os.path.exists(LAST_SETTINGS_PATH):
                with open(LAST_SETTINGS_PATH, "r", encoding="utf-8") as f:
                    last = json.load(f)
        except Exception as e:
            logger.debug("[StockHeatmap] could not read last_settings.json: %s", e)
        template_params["heatmap_last"] = last if isinstance(last, dict) else {}
        template_params["api_key"] = {
            "required": True,
            "service": "Trading 212",
            "expected_key": ENV_KEY,
        }
        return template_params

    def _save_last_settings(self, period, environment, title, show_balance=True):
        try:
            with open(LAST_SETTINGS_PATH, "w", encoding="utf-8") as f:
                json.dump({"period": period, "environment": environment, "title": title,
                           "show_balance": "true" if show_balance else "false"},
                          f, indent=2, ensure_ascii=False)
        except Exception as e:
            logger.debug("[StockHeatmap] could not write last_settings.json: %s", e)

    # ---- drawing ---------------------------------------------------- #

    def _message_image(self, width, height, message):
        image = Image.new("RGB", (width, height), BG)
        draw = ImageDraw.Draw(image)
        font = _load_font(22, bold=True)
        tw = draw.textlength(message, font=font)
        draw.text(((width - tw) / 2, height / 2 - 16), message, font=font, fill=INK_BLACK)
        return image

    def _draw_header(self, draw, width, title, period, total_value, currency, note="",
                     show_balance=True):
        draw.rectangle([0, 0, width, HEADER_H], fill=HEADER_BG)
        draw.text((16, 9), title.upper(), font=_load_font(24, bold=True), fill=HEADER_TEXT)

        # Invested total: large, bold, right-aligned, with a small caption
        # under it. Optional (the "Show account value" setting).
        if show_balance and total_value:
            right = width - 16
            vfont = _load_font(30, bold=True)
            vtxt = _format_value(total_value, currency)
            draw.text((right - draw.textlength(vtxt, font=vfont), 6), vtxt,
                      font=vfont, fill=HEADER_TEXT)
            cfont = _load_font(12)
            draw.text((right - draw.textlength("invested", font=cfont), 41), "invested",
                      font=cfont, fill=HEADER_TEXT)

        bits = [note] if note else [f"{PERIODS[period]['label']} price change"]
        bits.append("as of " + datetime.now().strftime("%d %b %H:%M"))
        draw.text((17, 40), "   ".join(bits), font=_load_font(13), fill=HEADER_TEXT)

    def _draw_tile(self, draw, rect, item, cap):
        x0, y0, x1, y1 = rect
        x0 += TILE_GAP / 2
        y0 += TILE_GAP / 2
        x1 -= TILE_GAP / 2
        y1 -= TILE_GAP / 2
        tw, th = x1 - x0, y1 - y0
        if tw < 3 or th < 3:
            return

        is_others = item.get("is_others")
        pct = item.get("pct")
        shade = None if is_others else _change_fill(pct, cap)
        radius = 6 if min(tw, th) > 18 else 2
        draw.rounded_rectangle([x0, y0, x1, y1], radius=radius, fill=TILE_OTHERS)
        if shade:
            _fill_grain(draw._image, (x0, y0, x1, y1), shade[0], shade[1],
                        lambda md, ox, oy: md.rounded_rectangle(
                            [x0 - ox, y0 - oy, x1 - ox, y1 - oy], radius=radius, fill=255))
        draw.rounded_rectangle([x0, y0, x1, y1], radius=radius, outline=TILE_OUTLINE, width=1)

        colour = (TILE_TEXT_ON_STRONG if (shade and shade[1] >= TILE_WHITE_TEXT_FROM)
                  else TILE_TEXT)
        disp = item["display"]

        # Ticker: shrink to fit the tile, down to a small but still-readable size.
        tsize = int(max(6, min(30, th * 0.34, tw * 0.46)))
        tfont = _load_font(tsize, bold=True)
        while tsize > 6 and draw.textlength(disp, font=tfont) > tw - 4:
            tsize -= 1
            tfont = _load_font(tsize, bold=True)
        # One point below the fitted size, across the board (user preference).
        if tsize > 6:
            tsize -= 1
            tfont = _load_font(tsize, bold=True)
        show_ticker = th >= 9 and draw.textlength(disp, font=tfont) <= tw - 3

        # A change to show (not the OTHERS "N holdings" line, not a no-data
        # white tile) gets a small up/down triangle plus the signed percentage,
        # in the same black/white as the ticker (coloured text dithered badly).
        has_change = (not is_others) and (pct is not None)
        pct_txt = None
        if is_others:
            pct_txt = f"{item.get('count', 0)} holdings"
        elif pct is not None:
            pct_txt = f"{pct:+.2f}%"
        arrow_gap = 3

        def _arrow_w(size):
            return (max(6, int(size * 0.7)) + arrow_gap) if has_change else 0

        # Percentage: same shrink-to-fit approach as the ticker above, starting
        # from a larger "ideal" size and backing off only as far as this tile
        # actually needs. Without this, a single size computed from th/tw
        # fractions either fits every tile that size would allow or shows
        # nothing at all - so a tile with genuinely valid data (anything
        # coloured, since a white tile already means no data) could end up
        # hiding its percentage purely because it's a little smaller than its
        # greener neighbour, not because the data is missing.
        psize = int(max(6, min(17, th * 0.22, tw * 0.28)))
        pfont = _load_font(psize, bold=True)
        if pct_txt is not None:
            while psize > 6 and _arrow_w(psize) + draw.textlength(pct_txt, font=pfont) > tw - 3:
                psize -= 1
                pfont = _load_font(psize, bold=True)

        pct_colour = colour
        arrow_size = max(6, int(psize * 0.7))
        arrow_w = _arrow_w(psize)

        # Only add the percentage line when the ticker and it both fit stacked.
        show_pct = (pct_txt is not None
                    and th >= tsize + psize + 6
                    and arrow_w + draw.textlength(pct_txt, font=pfont) <= tw - 3)

        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        if show_ticker and show_pct:
            gap = 2 if tsize <= 12 else 3
            block = tsize + gap + psize
            ty = cy - block / 2
            draw.text((cx - draw.textlength(disp, font=tfont) / 2, ty), disp,
                      font=tfont, fill=colour)

            pct_w = draw.textlength(pct_txt, font=pfont)
            line_x = cx - (arrow_w + pct_w) / 2
            pct_y = ty + tsize + gap
            if has_change:
                _draw_arrow(draw, line_x, pct_y + (psize - arrow_size) / 2,
                            arrow_size, pct_colour, pct >= 0)
                line_x += arrow_w
            draw.text((line_x, pct_y), pct_txt, font=pfont, fill=pct_colour)
        elif show_ticker:
            draw.text((cx - draw.textlength(disp, font=tfont) / 2, cy - tsize / 2), disp,
                      font=tfont, fill=colour)

    def _draw_others_gauge(self, draw, rect, item, fg):
        """Render the OTHERS tile as a CNN-style Fear & Greed half-donut gauge.

        The "OTHERS" label and the grouped holdings count are kept at the top;
        the gauge (five coloured zones, a needle at the current value and the
        numeric score) fills the rest. Falls back to the plain OTHERS tile when
        the tile is too small or ``fg`` is missing.
        """
        x0, y0, x1, y1 = rect
        x0 += TILE_GAP / 2
        y0 += TILE_GAP / 2
        x1 -= TILE_GAP / 2
        y1 -= TILE_GAP / 2
        w, h = x1 - x0, y1 - y0
        value, rating, caption = fg if fg else (None, None, None)

        pad = 8
        bx0, by0, bx1, by1 = x0 + pad, y0 + pad, x1 - pad, y1 - pad
        bw, bh = bx1 - bx0, by1 - by0
        cx = (bx0 + bx1) / 2

        # top_h holds the OTHERS label + count; cap_gap is the room kept below
        # the hub for the rating word. Size the arc, then shrink it if the hub
        # and caption would overflow the bottom edge.
        top_h, cap_gap = 30, 20
        r_out = min(bw / 2.0 - 4, (bh - top_h - cap_gap) / 1.28)
        r_hub = min(34.0, max(12.0, r_out * 0.30))
        overflow = (by0 + top_h + r_out + r_hub + cap_gap) - by1
        if overflow > 0:
            r_out -= overflow
            r_hub = min(34.0, max(12.0, r_out * 0.30))
        if fg is None or w < 90 or h < 90 or r_out < 34:
            return self._draw_tile(draw, rect, item, DEFAULT_CAP)

        radius = 6 if min(w, h) > 18 else 2
        draw.rounded_rectangle([x0, y0, x1, y1], radius=radius, fill=TILE_OTHERS,
                               outline=TILE_OUTLINE, width=1)

        # --- kept from the old OTHERS tile: label + grouped holdings count ---
        label_font = _load_font(13, bold=True)
        count_font = _load_font(10)
        count_txt = f"{item.get('count', 0)} holdings"
        draw.text((cx - draw.textlength("OTHERS", font=label_font) / 2, by0),
                  "OTHERS", font=label_font, fill=INK_BLACK)
        draw.text((cx - draw.textlength(count_txt, font=count_font) / 2, by0 + 14),
                  count_txt, font=count_font, fill=INK_BLACK)

        # --- half-donut gauge -------------------------------------------- #
        cy = by0 + top_h + r_out                 # centre sits on the flat edge
        r_in = r_out * 0.60

        def _ang(v):                              # 0 -> 180deg (W), 100 -> 360deg (E)
            return 180.0 + 1.8 * max(0.0, min(100.0, v))

        # Each zone is a solid wedge with a 2 px white gap to its neighbours;
        # the centre is then carved out to leave a band. No rim on the active
        # zone - the needle and the coloured rating caption say which it is.
        gbox = (cx - r_out, cy - r_out, cx + r_out, cy + r_out)
        lo = 0.0
        for hi, key, _ in FG_ZONES:
            hi_c = min(hi, 100.0)
            ink, cover = FG_ZONE_COLOURS[key]

            def _band(md, ox, oy, a0=_ang(lo), a1=_ang(hi_c)):
                md.pieslice([cx - r_out - ox, cy - r_out - oy, cx + r_out - ox, cy + r_out - oy],
                            a0, a1, fill=255, outline=0, width=2)
                md.ellipse([cx - r_in - ox, cy - r_in - oy, cx + r_in - ox, cy + r_in - oy],
                           fill=0)
            _fill_grain(draw._image, gbox, ink, cover, _band)
            lo = hi_c

        # needle
        rad = math.radians(_ang(value))
        tip = (cx + (r_out - 4) * math.cos(rad), cy + (r_out - 4) * math.sin(rad))
        perp = rad + math.pi / 2
        bh_ = 4.5
        b1 = (cx + bh_ * math.cos(perp), cy + bh_ * math.sin(perp))
        b2 = (cx - bh_ * math.cos(perp), cy - bh_ * math.sin(perp))
        draw.polygon([b1, tip, b2], fill=INK_BLACK)

        # hub + numeric score
        draw.ellipse([cx - r_hub, cy - r_hub, cx + r_hub, cy + r_hub],
                     fill=INK_WHITE, outline=INK_BLACK, width=2)
        nsize = int(min(r_hub * 1.3, 20))
        draw.text((cx, cy), str(int(round(value))), font=_load_font(nsize, bold=True),
                  fill=INK_BLACK, anchor="mm")

        # rating caption, centred in the gap between the hub and the bottom edge
        rate_col = FG_CAPTION_COLOURS[rating]
        csize = 11
        cfont = _load_font(csize, bold=True)
        while csize > 7 and draw.textlength(caption, font=cfont) > bw:
            csize -= 1
            cfont = _load_font(csize, bold=True)
        draw.text((cx, (cy + r_hub + by1) / 2), caption,
                  font=cfont, fill=rate_col, anchor="mm")

    # ---- main entry point ----------------------------------------- #

    def generate_image(self, settings, device_config):
        settings = settings if isinstance(settings, dict) else {}

        secret = None
        if device_config is not None:
            secret = device_config.load_env_key(ENV_KEY)
        if not secret:
            raise RuntimeError(
                "Trading 212 API key not configured. Add STOCK_HEATMAP_SECRET on the "
                "API Keys page.")

        period = str(settings.get("period", DEFAULT_PERIOD)).strip().lower()
        if period not in PERIODS:
            period = DEFAULT_PERIOD
        environment = str(settings.get("environment", "live")).strip().lower()
        if environment not in ("live", "demo"):
            environment = "live"
        title = str(settings.get("title", "")).strip() or "Portfolio Heatmap"

        show_balance = str(settings.get("show_balance", "true")).strip().lower() not in (
            "false", "no", "off", "0")

        self._save_last_settings(period, environment, title, show_balance)

        width, height = 800, 480
        if device_config is not None and hasattr(device_config, "get_resolution"):
            try:
                width, height = device_config.get_resolution()
            except Exception:
                pass
            try:
                if device_config.get_config("orientation") == "vertical":
                    width, height = height, width
            except Exception:
                pass

        base = _t212_base(environment)
        try:
            positions = _fetch_positions(base, secret)
            instruments = _load_instruments(base, secret)
        except RuntimeError:
            raise
        except Exception as e:
            logger.error("[StockHeatmap] Trading 212 request failed: %s", e)
            raise RuntimeError("Trading 212 request failed, please check logs.")

        holdings, account_currency = [], ""
        for p in positions:
            if p["market_value"] <= 0:
                continue
            meta = instruments.get(p["ticker"], {})
            account_currency = account_currency or p.get("value_currency", "")
            holdings.append({
                "ticker": p["ticker"],
                "display": _display_ticker(p["ticker"]),
                "name": p["name"] or meta.get("shortName") or meta.get("name") or "",
                "isin": p.get("isin") or meta.get("isin") or "",
                "current_price": p.get("current_price") or 0.0,
                "market_value": p["market_value"],
            })

        if not holdings:
            return self._message_image(width, height, "No Trading 212 positions found.")

        # Daily change vs the last snapshot from an earlier day, then record
        # today's prices so tomorrow's render has a reference.
        history = _load_price_history()
        had_history = bool(history)
        today = date.today()
        lookback = PERIODS[period]["lookback_days"]
        for h in holdings:
            h["pct"] = _period_change(history, h["ticker"], h["current_price"],
                                      today, lookback)
        # Anything with no usable local reference (first boot, a new position,
        # a stale gap) is filled from Yahoo Finance so the map isn't blank.
        from_yahoo = _bootstrap_from_yahoo(history, holdings, today)
        _record_snapshot(history, holdings, today.isoformat())
        _save_price_history(history)

        note = ""
        if not any(h["pct"] is not None for h in holdings):
            note = ("Recording prices - daily change from the next update"
                    if not had_history else "No prior price snapshot yet")
        elif from_yahoo:
            note = "Initial change via Yahoo Finance"

        total_value = sum(h["market_value"] for h in holdings)
        holdings.sort(key=lambda x: x["market_value"], reverse=True)

        # Draw on an inner canvas inset FRAME_INSET on every side, then paste it
        # centred onto a white full-size image (photo-frame margin).
        full_w, full_h = width, height
        mx, my = round(full_w * FRAME_INSET), round(full_h * FRAME_INSET)
        width, height = full_w - 2 * mx, full_h - 2 * my

        image = Image.new("RGB", (width, height), BG)
        draw = ImageDraw.Draw(image)
        draw.fontmode = "1"   # no anti-aliased grey edges for the panel to dither
        self._draw_header(draw, width, title, period, total_value, account_currency, note,
                          show_balance)

        area_x, area_y = 6, HEADER_H + 6
        area_w, area_h = width - 12, height - HEADER_H - 12

        # The smallest fifth of holdings collapse into one "OTHERS" tile pinned
        # bottom-right; the rest are drawn individually, largest first.
        kept, others = _split_others(holdings)
        fear_greed = _fetch_fear_greed() if others else None
        for item, rect in _layout_tiles(kept, others, area_x, area_y, area_w, area_h):
            if item.get("is_others") and fear_greed:
                self._draw_others_gauge(draw, rect, item, fear_greed)
            else:
                self._draw_tile(draw, rect, item, DEFAULT_CAP)

        framed = Image.new("RGB", (full_w, full_h), INK_WHITE)
        framed.paste(image, (mx, my))
        return _snap_to_inks(framed)
