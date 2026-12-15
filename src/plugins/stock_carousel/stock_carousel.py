"""InkyPi **Stock Carousel** plugin.

Renders a single stock as a full detail page: a candlestick (or line) chart with
optional 50/200-day moving-average overlays, plus a grid of key statistics
(open, previous close, day high/low, day change, 52-week range, market cap,
volume, P/E, EPS, dividend yield).

The plugin is a *carousel*: the user configures an ordered list of stocks, each
with its own time range (1D / 1W / 1M / 3M / 6M / YTD / Max), and every call to
``generate_image`` renders the next stock in the list, wrapping to the first
when it reaches the end. The rotation pointer is kept in ``carousel_state.json``
inside the plugin folder because InkyPi's built-in playlist cycling only rotates
between separate plugin instances, not within a single one.

Data source: Yahoo Finance via ``yfinance`` (no API key).
"""

import os
import json
import math
import bisect
import hashlib
import logging
from datetime import datetime

import numpy as np
import yfinance as yf
from PIL import Image, ImageDraw, ImageFont

from plugins.base_plugin.base_plugin import BasePlugin

__version__ = "1.0.19"

logger = logging.getLogger(__name__)

# Absolute paths so file operations work regardless of the current directory.
PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))
MAP_FILE_PATH = os.path.join(PLUGIN_DIR, "market_map.json")
FONTS_DIR = os.path.join(PLUGIN_DIR, "fonts")
# Pre-fills the settings form after a dev "Update Now" (which never writes config).
LAST_SETTINGS_PATH = os.path.join(PLUGIN_DIR, "last_settings.json")
# Carousel rotation pointer, keyed by a hash of the configured stock list.
STATE_PATH = os.path.join(PLUGIN_DIR, "carousel_state.json")

MAX_STOCKS = 30

# Yahoo Finance period/interval ladders per range. The first strategy that
# returns usable data wins; later entries are fallbacks so weekends / holidays /
# thinly traded symbols don't yield an empty chart.
RANGE_STRATEGIES = {
    "1d":  [{"period": "1d",  "interval": "5m"},  {"period": "2d",  "interval": "5m"},
            {"period": "5d",  "interval": "15m"}],
    "1w":  [{"period": "5d",  "interval": "30m"}, {"period": "7d",  "interval": "60m"},
            {"period": "1mo", "interval": "1d"}],
    "1mo": [{"period": "1mo", "interval": "1d"},  {"period": "3mo", "interval": "1d"}],
    "3mo": [{"period": "3mo", "interval": "1d"},  {"period": "6mo", "interval": "1d"}],
    "6mo": [{"period": "6mo", "interval": "1d"},  {"period": "1y",  "interval": "1d"}],
    "ytd": [{"period": "ytd", "interval": "1d"},  {"period": "1y",  "interval": "1d"}],
    "max": [{"period": "max", "interval": "1wk"}, {"period": "10y", "interval": "1wk"},
            {"period": "5y",  "interval": "1d"}],
}
RANGE_LABELS = {
    "1d": "1 Day", "1w": "1 Week", "1mo": "1 Month", "3mo": "3 Months",
    "6mo": "6 Months", "ytd": "Year to Date", "max": "Max",
}
RANGE_ORDER = ["1d", "1w", "1mo", "3mo", "6mo", "ytd", "max"]
DEFAULT_RANGE = "1d"

DEFAULT_CHART = "candle"        # "candle" (bars) or "line"

DEFAULT_STOCKS = [
    {"symbol": "AAPL",  "name": "Apple Inc.",           "range": "1w",
     "chart": "candle", "ma50": False, "ma200": False},
    {"symbol": "MSFT",  "name": "Microsoft Corporation", "range": "1mo",
     "chart": "candle", "ma50": True,  "ma200": True},
    {"symbol": "^GSPC", "name": "S&P 500 Index",         "range": "ytd",
     "chart": "line",   "ma50": False, "ma200": True},
]

# --- Colours (saturated so they quantise cleanly onto the 7-colour e-ink palette) ---
WHITE = (255, 255, 255)
BLACK = (0, 0, 0)
GRID_GREY = (223, 223, 223)
ROW_GREY = (208, 208, 208)
UP_GREEN = (28, 160, 60)
DOWN_RED = (210, 45, 45)
# Header arrow + change text on the black bar: pure, fully saturated green/red
# so they map straight onto e-ink inks (the old pastel tints washed out).
HEADER_UP = (0, 200, 0)
HEADER_DOWN = (255, 0, 0)
# Blank margin on every side of the image, as a fraction of width/height, so the
# layout isn't tucked under the photo-frame edge.
FRAME_INSET = 0.01
# Moving averages are always drawn as lines: 50-day = dark burgundy, 200-day = navy.
# Kept dark so they survive e-ink quantisation (the old pale purple/blue vanished).
MA50_COLOR = (128, 0, 32)
MA200_COLOR = (0, 0, 128)
# Under-curve fill for the Line chart style, same faded-tint-to-white gradient as
# stock_tracker's sparkline (not used for candlesticks or the MA overlays).
LINE_FILL_UP = (215, 238, 215)
LINE_FILL_DOWN = (238, 215, 215)
# Traded-volume bars use the exact candle colours: the earlier muted tints
# (150,200,150) / (225,150,150) quantised away to white on the e-ink panel.
VOLUME_UP = UP_GREEN
VOLUME_DOWN = DOWN_RED

CURRENCY_SYMBOLS = {
    "USD": "$", "GBP": "£", "EUR": "€", "JPY": "¥", "CNY": "¥",
    "CHF": "CHF ", "CAD": "C$", "AUD": "A$", "NZD": "NZ$", "HKD": "HK$",
}


# --------------------------------------------------------------------------- #
# Fonts / small drawing + formatting helpers (ported from stock_tracker)
# --------------------------------------------------------------------------- #
def _load_font(size, bold=False):
    """TrueType font at ``size`` px, preferring the plugin's bundled ``fonts/``,
    then common system fonts, and finally Pillow's fixed bitmap font (which
    ignores ``size`` — a warning is logged if it is reached)."""
    if bold:
        bundled = ["BBCReithSans_Bd.ttf", "ARIALBD.TTF", "ARIAL.TTF"]
        system = ["arialbd.ttf", "DejaVuSans-Bold.ttf"]
    else:
        bundled = ["BBCReithSans_Rg.ttf", "ARIAL.TTF"]
        system = ["arial.ttf", "DejaVuSans.ttf"]

    for name in bundled:
        try:
            return ImageFont.truetype(os.path.join(FONTS_DIR, name), size)
        except (OSError, IOError):
            continue
    for name in system:
        try:
            return ImageFont.truetype(name, size)
        except (OSError, IOError):
            continue

    logger.warning("[StockCarousel] No TrueType font available; falling back to "
                   "Pillow's fixed-size bitmap font (requested size %s ignored).", size)
    return ImageFont.load_default()


def _draw_right(draw, x_right, y, text, font, fill):
    """Draws ``text`` so its right edge sits at ``x_right``."""
    width = draw.textlength(text, font=font)
    draw.text((x_right - width, y), text, font=font, fill=fill)


def _draw_arrow(draw, x, top, color, is_up, size=10):
    """Small up/down triangle drawn as a polygon (font-independent)."""
    if is_up:
        pts = [(x, top + size), (x + size, top + size), (x + size / 2, top)]
    else:
        pts = [(x, top), (x + size, top), (x + size / 2, top + size)]
    draw.polygon(pts, fill=color)


def _is_num(v):
    return v is not None and not (isinstance(v, float) and math.isnan(v))


def _first_num(*vals):
    for v in vals:
        if _is_num(v):
            try:
                return float(v)
            except (TypeError, ValueError):
                continue
    return None


def _format_price(price, currency):
    """Formats a quote in its local currency. Yahoo reports London-listed shares
    in pence (currency code ``GBp``); those are shown in pounds."""
    if not _is_num(price):
        return "—"
    code = (currency or "USD").strip()
    if code == "GBp":
        return f"£{price / 100:,.2f}"
    prefix = CURRENCY_SYMBOLS.get(code.upper())
    if prefix:
        return f"{prefix}{price:,.2f}"
    return f"{price:,.2f} {code.upper()}"


def _signed_price(delta, currency):
    if not _is_num(delta):
        return "—"
    sign = "+" if delta >= 0 else "-"
    body = _format_price(abs(delta), currency)
    return f"{sign}{body}"


def _human_number(n):
    """Compact magnitude, e.g. 1.23T / 4.50B / 812.0M / 5,120."""
    if not _is_num(n):
        return "—"
    n = float(n)
    sign = "-" if n < 0 else ""
    n = abs(n)
    for suffix, threshold in (("T", 1e12), ("B", 1e9), ("M", 1e6), ("K", 1e3)):
        if n >= threshold:
            return f"{sign}{n / threshold:.2f}{suffix}"
    return f"{sign}{n:,.0f}"


def _fmt_num(x, dp=2):
    if not _is_num(x):
        return "—"
    return f"{float(x):,.{dp}f}"


def _fmt_pct(x):
    if not _is_num(x):
        return "—"
    x = float(x)
    return f"{x:+,.0f}%" if abs(x) >= 1000 else f"{x:+.2f}%"


def _fmt_div_yield(dy):
    """``dy`` is already a percentage number (e.g. 0.34 -> "0.34%")."""
    if not _is_num(dy):
        return "—"
    return f"{float(dy):.2f}%"


def _to_naive_utc(ts):
    """Best-effort conversion of a pandas Timestamp to tz-naive UTC so intraday
    (exchange-tz) and daily MA timestamps can be compared."""
    try:
        if getattr(ts, "tzinfo", None) is not None:
            return ts.tz_convert("UTC").tz_localize(None)
        return ts
    except Exception:
        try:
            return ts.tz_localize(None)
        except Exception:
            return ts


def _fmt_axis_date(ts, range_key):
    try:
        if range_key == "1d":
            return ts.strftime("%H:%M")
        if range_key == "1w":
            return ts.strftime("%a %H:%M")
        if range_key in ("1mo", "3mo", "6mo", "ytd"):
            return ts.strftime("%d %b")
        return ts.strftime("%b %Y")
    except Exception:
        return ""


def ensure_market_map_exists():
    """Builds ``market_map.json`` (the fuzzy-search symbol library) only if it is
    missing or truncated. The file is shipped with the plugin, so this is
    normally a no-op."""
    if not os.path.exists(MAP_FILE_PATH) or os.path.getsize(MAP_FILE_PATH) < 200:
        logger.info("[StockCarousel] market_map.json missing or invalid. Building library...")
        try:
            from .build_market_map import generate_market_map
            generate_market_map(MAP_FILE_PATH)
        except ImportError:
            try:
                import build_market_map
                build_market_map.generate_market_map(MAP_FILE_PATH)
            except Exception as e:
                logger.error("[StockCarousel] Failed to import/run build_market_map: %s", e)
        except Exception as e:
            logger.error("[StockCarousel] Failed to generate market map: %s", e)


ensure_market_map_exists()


# --------------------------------------------------------------------------- #
# Carousel rotation state
# --------------------------------------------------------------------------- #
def _carousel_key(stocks):
    raw = "|".join(f"{s['symbol'].upper()}:{s['range']}" for s in stocks)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _read_state():
    try:
        if os.path.exists(STATE_PATH):
            with open(STATE_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, dict) else {}
    except Exception as e:
        logger.debug("[StockCarousel] Could not read carousel_state.json: %s", e)
    return {}


def _write_state(state):
    try:
        with open(STATE_PATH, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
    except Exception as e:
        logger.debug("[StockCarousel] Could not write carousel_state.json: %s", e)


# --------------------------------------------------------------------------- #
# Chart drawing
# --------------------------------------------------------------------------- #
def _y_of(value, y_min, y_max, y0, y1):
    if y_max <= y_min:
        return y1
    return y1 - (value - y_min) / (y_max - y_min) * (y1 - y0)


def _time_to_x(ts, candle_times, x0, x1):
    """Maps a timestamp to an x pixel using the candle *index* spacing (so the
    chart has no weekend gaps) with linear interpolation between candles."""
    n = len(candle_times)
    if n < 2:
        return x0
    if ts <= candle_times[0]:
        return x0
    if ts >= candle_times[-1]:
        return x1
    hi = bisect.bisect_left(candle_times, ts)
    t0, t1 = candle_times[hi - 1], candle_times[hi]
    span = (t1 - t0).total_seconds() or 1.0
    frac = (ts - t0).total_seconds() / span
    pos = (hi - 1 + frac) / (n - 1)
    return x0 + pos * (x1 - x0)


def _draw_price_axis(draw, plot_box, label_x, y_min, y_max, font, currency, steps=4):
    x0, y0, x1, y1 = plot_box
    for k in range(steps + 1):
        val = y_min + (y_max - y_min) * k / steps
        py = _y_of(val, y_min, y_max, y0, y1)
        draw.line([(x0, py), (x1, py)], fill=GRID_GREY, width=1)
        _draw_right(draw, label_x, py - font.size // 2, _format_price(val, currency),
                    font, BLACK)


def _draw_time_axis(draw, plot_box, times, range_key, font, n_ticks):
    """Evenly spaced date/time labels (and faint vertical gridlines) along the
    bottom of the chart."""
    x0, y0, x1, y1 = plot_box
    n = len(times)
    if n < 2 or n_ticks < 2:
        return
    for k in range(n_ticks):
        frac = k / (n_ticks - 1)
        px = x0 + frac * (x1 - x0)
        idx = min(n - 1, max(0, int(round(frac * (n - 1)))))
        label = _fmt_axis_date(times[idx], range_key)
        if not label:
            continue
        if 0 < k < n_ticks - 1:
            draw.line([(px, y0), (px, y1)], fill=GRID_GREY, width=1)
        tw = draw.textlength(label, font=font)
        if k == 0:
            tx = x0
        elif k == n_ticks - 1:
            tx = x1 - tw
        else:
            tx = px - tw / 2
        draw.text((tx, y1 + 3), label, font=font, fill=BLACK)


def _draw_candles(draw, plot_box, candles, y_min, y_max):
    x0, y0, x1, y1 = plot_box
    n = len(candles)
    if n == 0:
        return
    step = (x1 - x0) / n
    body_w = max(1.0, min(16.0, step * 0.62))
    for i, (_t, o, h, l, c) in enumerate(candles):
        cx = x0 + (i + 0.5) * step
        col = UP_GREEN if c >= o else DOWN_RED
        draw.line([(cx, _y_of(h, y_min, y_max, y0, y1)),
                   (cx, _y_of(l, y_min, y_max, y0, y1))], fill=col, width=1)
        top = _y_of(max(o, c), y_min, y_max, y0, y1)
        bot = _y_of(min(o, c), y_min, y_max, y0, y1)
        if bot - top < 1:
            bot = top + 1
        draw.rectangle([cx - body_w / 2, top, cx + body_w / 2, bot], fill=col)


def _draw_volume_bars(draw, vol_box, candles, volumes):
    """Traded-volume bars in a thin strip below the price chart, one per candle,
    colored the same way as the candles (green when that period's close >= open,
    red otherwise) but muted. Bar height is relative to the tallest bar in the
    visible window, not an absolute scale."""
    x0, y0, x1, y1 = vol_box
    n = min(len(candles), len(volumes))
    if n == 0:
        return
    vmax = max(volumes[:n]) or 1.0
    step = (x1 - x0) / n
    body_w = max(1.0, min(16.0, step * 0.62))
    for i in range(n):
        v = volumes[i]
        if v <= 0:
            continue
        _t, o, _h, _l, c = candles[i]
        cx = x0 + (i + 0.5) * step
        top = y1 - (v / vmax) * (y1 - y0)
        col = VOLUME_UP if c >= o else VOLUME_DOWN
        draw.rectangle([cx - body_w / 2, top, cx + body_w / 2, y1], fill=col)


def _draw_smooth_polyline(image, clip_box, points, color, width=2, scale=3):
    """Anti-aliased polyline. ``ImageDraw.line`` has no anti-aliasing, so a
    sloped MA / close line comes out stair-stepped. Render it ``scale``x larger
    on a transparent layer (with rounded joints), downsample with LANCZOS, and
    composite it back onto ``image``. The layer is sized to ``clip_box`` so the
    stroke is also clipped to the plot area for free."""
    if len(points) < 2:
        return
    x0, y0, x1, y1 = clip_box
    ox, oy = int(math.floor(x0)), int(math.floor(y0))
    w = max(1, int(math.ceil(x1)) - ox)
    h = max(1, int(math.ceil(y1)) - oy)
    layer = Image.new("RGBA", (w * scale, h * scale), (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    sp = [((px - ox) * scale, (py - oy) * scale) for px, py in points]
    stroke = max(1, int(round(width * scale)))
    ld.line(sp, fill=(color[0], color[1], color[2], 255), width=stroke, joint="curve")
    # round the end caps so short/steep segments don't look chopped
    r = stroke / 2.0
    for cx, cy in (sp[0], sp[-1]):
        ld.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(color[0], color[1], color[2], 255))
    layer = layer.resize((w, h), Image.LANCZOS)
    image.paste(layer, (ox, oy), layer)


def _draw_line_gradient_fill(image, plot_box, points, is_up):
    """Fills the area under a close-price line with a top-to-bottom gradient:
    a faded tint right beneath the line fading to white by the bottom of the
    chart, column by column — the same effect as stock_tracker's sparkline
    fill, vectorised with numpy since this chart is much wider."""
    x0, y0, x1, y1 = plot_box
    ix0, iy0 = int(math.floor(x0)), int(math.floor(y0))
    ix1, iy1 = int(math.ceil(x1)), int(math.ceil(y1))
    w, h = ix1 - ix0, iy1 - iy0
    if w <= 0 or h <= 0:
        return

    xs = np.array([p[0] for p in points], dtype=float)
    ys = np.array([p[1] for p in points], dtype=float)
    cols = np.arange(ix0, ix1, dtype=float)
    line_y = np.clip(np.interp(cols, xs, ys), iy0, iy1)          # (w,)

    rows = np.arange(iy0, iy1, dtype=float).reshape(-1, 1)       # (h, 1)
    span = np.maximum(iy1 - line_y, 1.0).reshape(1, -1)          # (1, w)
    factor = np.clip((rows - line_y.reshape(1, -1)) / span, 0.0, 1.0)  # (h, w)
    below_line = rows >= line_y.reshape(1, -1)

    base = np.array(LINE_FILL_UP if is_up else LINE_FILL_DOWN, dtype=float)
    white = np.array((255.0, 255.0, 255.0))
    rgb = base + factor[..., None] * (white - base)
    alpha = np.where(below_line, 255, 0).astype(np.uint8)
    rgba = np.dstack([rgb, alpha]).astype(np.uint8)

    layer = Image.fromarray(rgba, mode="RGBA")
    image.paste(layer, (ix0, iy0), layer)


def _draw_close_line(image, plot_box, closes, y_min, y_max, is_up):
    x0, y0, x1, y1 = plot_box
    n = len(closes)
    if n < 2:
        return
    col = UP_GREEN if is_up else DOWN_RED
    pts = [(x0 + i * (x1 - x0) / (n - 1), _y_of(c, y_min, y_max, y0, y1))
           for i, c in enumerate(closes)]
    _draw_line_gradient_fill(image, plot_box, pts, is_up)
    _draw_smooth_polyline(image, plot_box, pts, col, width=2)


def _draw_ma(image, plot_box, seg_pts, candle_times, y_min, y_max, color):
    """Draws a smoothed moving-average polyline, clipped to the plot box. Points
    whose value falls outside the (candle-derived) price window are dropped so
    the MA never rescales the chart or scribbles over the axis. Returns True if
    any segment was actually drawn."""
    x0, y0, x1, y1 = plot_box
    if not seg_pts:
        return False
    pts = [(_time_to_x(t, candle_times, x0, x1), _y_of(v, y_min, y_max, y0, y1))
           for t, v in seg_pts if y_min <= v <= y_max]
    if len(pts) == 1:
        pts = [(x0, pts[0][1]), (x1, pts[0][1])]
    if len(pts) < 2:
        return False
    _draw_smooth_polyline(image, plot_box, pts, color, width=2)
    return True


class StockCarousel(BasePlugin):
    """Rotating single-stock detail view for InkyPi."""

    # ----------------------------- settings ------------------------------- #
    def generate_settings_template(self):
        template_params = super().generate_settings_template()
        last_rows = {}
        try:
            if os.path.exists(LAST_SETTINGS_PATH):
                with open(LAST_SETTINGS_PATH, "r", encoding="utf-8") as f:
                    last_rows = json.load(f)
        except Exception as e:
            logger.debug("[StockCarousel] Could not read last_settings.json: %s", e)
        template_params["stock_last"] = last_rows if isinstance(last_rows, dict) else {}
        template_params["range_order"] = RANGE_ORDER
        template_params["range_labels"] = RANGE_LABELS
        return template_params

    def _parse_stock_settings(self, settings):
        """Ordered list of ``{symbol, name, range, chart, ma50, ma200}`` from the
        numbered ``ticker_N`` / ``name_N`` / ``range_N`` / ``chart_N`` /
        ``ma50_N`` / ``ma200_N`` form fields. Rows with a blank symbol are
        dropped."""
        stocks = []
        if isinstance(settings, dict):
            indices = sorted(
                int(key.split("_", 1)[1])
                for key in settings
                if key.startswith("ticker_") and key.split("_", 1)[1].isdigit()
            )
            for i in indices:
                symbol = str(settings.get(f"ticker_{i}", "")).strip()
                if not symbol:
                    continue
                name = str(settings.get(f"name_{i}", "")).strip()
                rng = str(settings.get(f"range_{i}", DEFAULT_RANGE)).strip().lower()
                if rng not in RANGE_STRATEGIES:
                    rng = DEFAULT_RANGE
                chart = str(settings.get(f"chart_{i}", DEFAULT_CHART)).strip().lower()
                if chart not in ("candle", "line"):
                    chart = DEFAULT_CHART
                stocks.append({
                    "symbol": symbol,
                    "name": name,
                    "range": rng,
                    "chart": chart,
                    "ma50": str(settings.get(f"ma50_{i}", "")).strip().lower() == "true",
                    "ma200": str(settings.get(f"ma200_{i}", "")).strip().lower() == "true",
                })
        if not stocks:
            stocks = [dict(s) for s in DEFAULT_STOCKS]
        return stocks[:MAX_STOCKS]

    def _save_last_settings(self, stocks):
        rows = {}
        for i, s in enumerate(stocks, start=1):
            rows[f"ticker_{i}"] = s["symbol"]
            rows[f"name_{i}"] = s["name"]
            rows[f"range_{i}"] = s["range"]
            rows[f"chart_{i}"] = s["chart"]
            rows[f"ma50_{i}"] = "true" if s["ma50"] else "false"
            rows[f"ma200_{i}"] = "true" if s["ma200"] else "false"
        try:
            with open(LAST_SETTINGS_PATH, "w", encoding="utf-8") as f:
                json.dump(rows, f, indent=2, ensure_ascii=False)
        except Exception as e:
            logger.debug("[StockCarousel] Could not write last_settings.json: %s", e)

    def _next_index(self, stocks, advance=True):
        """Current carousel position for this stock list, advancing the stored
        pointer by one so the next render shows the next stock."""
        if not stocks:
            return 0
        key = _carousel_key(stocks)
        state = _read_state()
        entry = state.get(key) if isinstance(state.get(key), dict) else {}
        idx = int(entry.get("index", 0)) % len(stocks)
        if advance:
            state = {key: {"index": (idx + 1) % len(stocks),
                           "updated": datetime.now().isoformat(timespec="seconds")}}
            _write_state(state)
        return idx

    # ------------------------------ data --------------------------------- #
    def get_company_name(self, symbol):
        symbol_upper = symbol.strip().upper()
        try:
            if os.path.exists(MAP_FILE_PATH):
                with open(MAP_FILE_PATH, "r", encoding="utf-8") as f:
                    for item in json.load(f):
                        item_symbol = (item.get("s") or item.get("symbol") or "").upper()
                        if item_symbol == symbol_upper:
                            return item.get("n") or item.get("name") or symbol_upper
        except Exception as e:
            logger.debug("[StockCarousel] market map name lookup failed: %s", e)
        try:
            info = yf.Ticker(symbol_upper).info
            return info.get("shortName") or info.get("longName") or symbol_upper
        except Exception:
            return symbol_upper

    def _compute_moving_averages(self, ticker, candle_times_naive, range_key):
        """``{"ma50": [(t, v), ...], "ma200": [...]}`` (tz-naive timestamps),
        clipped to the visible window. Intraday ranges (1D / 1W) don't span
        enough calendar time to draw a meaningful sloped average, so a flat
        two-point reference line at the latest MA value is returned instead."""
        out = {}
        intraday = range_key in ("1d", "1w")
        try:
            daily = ticker.history(period="2y", interval="1d")
            if daily is None or daily.empty:
                daily = ticker.history(period="max", interval="1d")
            if daily is None or daily.empty:
                raise ValueError("no daily history")
            close = daily["Close"].dropna()
            close.index = [_to_naive_utc(t) for t in close.index]
            win_start, win_end = candle_times_naive[0], candle_times_naive[-1]
            for label, window in (("ma50", 50), ("ma200", 200)):
                if len(close) < window:
                    continue
                sma = close.rolling(window).mean().dropna()
                seg = [(t, float(v)) for t, v in sma.items() if win_start <= t <= win_end]
                if intraday or len(seg) < 3:
                    last_val = float(sma.iloc[-1])
                    seg = [(win_start, last_val), (win_end, last_val)]
                out[label] = seg
        except Exception as e:
            logger.debug("[StockCarousel] MA computation failed: %s", e)
            # Fall back to fast_info's precomputed averages as flat reference lines.
            try:
                fi = ticker.fast_info
                win_start, win_end = candle_times_naive[0], candle_times_naive[-1]
                for label, attr in (("ma50", "fifty_day_average"),
                                    ("ma200", "two_hundred_day_average")):
                    val = _first_num(getattr(fi, attr, None))
                    if val is not None:
                        out[label] = [(win_start, val), (win_end, val)]
            except Exception:
                pass
        return out

    def fetch_stock(self, symbol, name, range_key, want_ma50=False, want_ma200=False):
        symbol = symbol.strip()
        strategies = list(RANGE_STRATEGIES.get(range_key, RANGE_STRATEGIES[DEFAULT_RANGE]))

        ticker = yf.Ticker(symbol)
        hist = None
        for strat in strategies:
            try:
                h = ticker.history(period=strat["period"], interval=strat["interval"])
                if h is not None and not h.empty and len(h) > 2:
                    hist = h
                    break
            except Exception as e:
                logger.debug("[StockCarousel] history %s failed for %s: %s", strat, symbol, e)
        if hist is None or hist.empty:
            return None

        hist = hist.dropna(subset=["Open", "High", "Low", "Close"])
        if len(hist) < 2:
            return None

        currency = "USD"
        try:
            cur = ticker.get_history_metadata().get("currency")
            if cur:
                currency = cur
        except Exception:
            pass

        times = list(hist.index)
        opens = [float(v) for v in hist["Open"].tolist()]
        highs = [float(v) for v in hist["High"].tolist()]
        lows = [float(v) for v in hist["Low"].tolist()]
        closes = [float(v) for v in hist["Close"].tolist()]
        vols = [float(v) for v in hist["Volume"].tolist()] if "Volume" in hist else []

        last_price = closes[-1]
        window_start = closes[0]
        window_change = last_price - window_start
        window_pct = (window_change / window_start * 100) if window_start else 0.0

        info = {}
        try:
            info = ticker.info or {}
        except Exception as e:
            logger.debug("[StockCarousel] .info failed for %s: %s", symbol, e)

        fast = {}
        try:
            fi = ticker.fast_info
            for attr in ("open", "day_high", "day_low", "previous_close", "last_volume",
                         "market_cap", "year_high", "year_low", "last_price"):
                fast[attr] = _first_num(getattr(fi, attr, None))
        except Exception as e:
            logger.debug("[StockCarousel] fast_info failed for %s: %s", symbol, e)

        day_open = _first_num(fast.get("open"), info.get("open"),
                              info.get("regularMarketOpen"), opens[-1])
        prev_close = _first_num(fast.get("previous_close"), info.get("previousClose"),
                                info.get("regularMarketPreviousClose"))
        day_high = _first_num(fast.get("day_high"), info.get("dayHigh"),
                              info.get("regularMarketDayHigh"), max(highs))
        day_low = _first_num(fast.get("day_low"), info.get("dayLow"),
                             info.get("regularMarketDayLow"), min(lows))
        year_high = _first_num(fast.get("year_high"), info.get("fiftyTwoWeekHigh"))
        year_low = _first_num(fast.get("year_low"), info.get("fiftyTwoWeekLow"))
        market_cap = _first_num(fast.get("market_cap"), info.get("marketCap"))
        volume = _first_num(fast.get("last_volume"), info.get("volume"),
                            info.get("regularMarketVolume"), vols[-1] if vols else None)
        pe = _first_num(info.get("trailingPE"))
        if pe is not None and pe <= 0:
            pe = None
        eps = _first_num(info.get("trailingEps"))
        # Yahoo's ``dividendYield`` is already a percentage (e.g. 0.34 -> 0.34%).
        div_yield = _first_num(info.get("dividendYield"))

        if prev_close:
            day_change = last_price - prev_close
            day_pct = day_change / prev_close * 100
        else:
            day_change, day_pct = window_change, window_pct

        candle_times_naive = [_to_naive_utc(t) for t in times]
        ma = {}
        if want_ma50 or want_ma200:
            ma = self._compute_moving_averages(ticker, candle_times_naive, range_key)
            if not want_ma50:
                ma.pop("ma50", None)
            if not want_ma200:
                ma.pop("ma200", None)

        return {
            "symbol": symbol.upper(),
            "name": (name.strip() or self.get_company_name(symbol)
                     or info.get("shortName") or symbol.upper()),
            "currency": currency,
            "range": range_key,
            "times": times,
            "times_naive": candle_times_naive,
            "candles": list(zip(times, opens, highs, lows, closes)),
            "closes": closes,
            "highs": highs,
            "lows": lows,
            "volumes": vols,
            "last_price": last_price,
            "window_change": window_change,
            "window_pct": window_pct,
            "day_change": day_change,
            "day_pct": day_pct,
            "open": day_open,
            "prev_close": prev_close,
            "day_high": day_high,
            "day_low": day_low,
            "year_high": year_high,
            "year_low": year_low,
            "market_cap": market_cap,
            "volume": volume,
            "pe": pe,
            "eps": eps,
            "div_yield": div_yield,
            "ma": ma,
        }

    # ---------------------------- rendering ------------------------------ #
    def generate_image(self, settings, device_config=None):
        settings = settings if isinstance(settings, dict) else {}
        stocks = self._parse_stock_settings(settings)

        self._save_last_settings(stocks)
        idx = self._next_index(stocks, advance=True)
        current = stocks[idx]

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

        # Everything is drawn onto an inner canvas inset FRAME_INSET (1%) on every
        # side, then pasted centred onto a white full-size image, so nothing sits
        # right against the edge of the physical photo frame.
        canvas = Image.new("RGB", (width, height), WHITE)
        mx = round(width * FRAME_INSET)
        my = round(height * FRAME_INSET)
        width, height = width - 2 * mx, height - 2 * my
        image = Image.new("RGB", (width, height), WHITE)
        draw = ImageDraw.Draw(image)

        data = None
        try:
            data = self.fetch_stock(current["symbol"], current["name"], current["range"],
                                    current["ma50"], current["ma200"])
        except Exception as e:
            logger.error("[StockCarousel] fetch failed for %s: %s", current["symbol"], e)

        if not data:
            self._draw_error(draw, width, height, current, idx, len(stocks))
        else:
            self._render(image, draw, width, height, data, current["chart"], idx, len(stocks))
        canvas.paste(image, (mx, my))
        return canvas

    def _draw_error(self, draw, width, height, current, idx, count):
        f_sym = _load_font(20, bold=True)
        f_msg = _load_font(16)
        f_small = _load_font(11)
        draw.rectangle([(0, 0), (width, 68)], fill=BLACK)
        draw.text((12, 18), current["symbol"].upper(), font=f_sym, fill=WHITE)
        draw.text((14, height // 2 - 12),
                  f"Could not load data for {current['symbol'].upper()}.",
                  font=f_msg, fill=DOWN_RED)
        draw.text((14, height // 2 + 12),
                  "Check the ticker symbol, or the network connection.",
                  font=f_small, fill=BLACK)
        _draw_right(draw, width - 12, height - 20, f"{idx + 1} / {count}",
                   _load_font(12, bold=True), BLACK)

    def _render(self, image, draw, width, height, d, chart_type, idx, count):
        cur = d["currency"]
        pad = 12
        narrow = width < 640

        # --- Header font sizes: tweak these two freely, the header resizes. ---
        f_sym = _load_font(30, bold=True)      # ticker
        f_name = _load_font(24)               # company name
        f_price = _load_font(24, bold=True)   # last price
        f_chg = _load_font(20, bold=True)     # change / range line

        f_axis = _load_font(14)
        f_lab = _load_font(14)
        f_val = _load_font(16, bold=True)
        f_legend = _load_font(14, bold=True)

        # ------------------------------ header --------------------------- #
        # Two rows, each sized from its fonts so the header grows to fit:
        # ticker + price on top, company name + change / range below.
        top_pad, row_gap, bot_pad = 6, 5, 6
        row1_h = max(f_sym.size, f_price.size)
        row2_h = max(f_name.size, f_chg.size)
        header_h = top_pad + row1_h + row_gap + row2_h + bot_pad
        r1, r2 = top_pad, top_pad + row1_h + row_gap

        draw.rectangle([(0, 0), (width, header_h)], fill=BLACK)
        # bottom-align each item within its row so mixed sizes share a baseline
        draw.text((pad, r1 + row1_h - f_sym.size), d["symbol"], font=f_sym, fill=WHITE)
        _draw_right(draw, width - pad, r1 + row1_h - f_price.size,
                    _format_price(d["last_price"], cur), f_price, WHITE)

        w_up = d["window_change"] >= 0
        hcol = HEADER_UP if w_up else HEADER_DOWN
        chg_text = (f"{_signed_price(d['window_change'], cur)} "
                    f"({_fmt_pct(d['window_pct'])})   {RANGE_LABELS.get(d['range'], d['range'])}")
        chg_w = draw.textlength(chg_text, font=f_chg)
        chg_y = r2 + row2_h - f_chg.size
        _draw_right(draw, width - pad, chg_y, chg_text, f_chg, hcol)
        arrow_sz = max(9, int(f_chg.size * 0.7))
        arrow_x = width - pad - chg_w - arrow_sz - 8
        _draw_arrow(draw, arrow_x, chg_y + int(f_chg.size * 0.22), hcol, w_up, size=arrow_sz)

        name = d["name"] or d["symbol"]
        max_name_px = arrow_x - pad - 14
        while name and draw.textlength(name, font=f_name) > max_name_px and len(name) > 3:
            name = name[:-2]
        if name != (d["name"] or d["symbol"]):
            name = name.rstrip() + "…"
        draw.text((pad, r2 + row2_h - f_name.size), name, font=f_name, fill=(205, 205, 205))

        # --------------------------- geometry --------------------------- #
        stat_cols = 2 if narrow else 5
        stat_items = self._stat_items(d, cur)
        stat_rows = math.ceil(len(stat_items) / stat_cols)
        # Row height comes from the fonts' actual rendered ink, not a hand-picked
        # constant, so the label/value pair and the gap to the next row's label
        # can't crowd regardless of future font tweaks. "Ag" exercises both a
        # cap-height ascender and a descender, a reasonable worst case for our
        # short label/value strings.
        lab_ink_h = draw.textbbox((0, 0), "Ag", font=f_lab)[3]
        val_ink_h = draw.textbbox((0, 0), "Ag", font=f_val)[3]
        val_offset = lab_ink_h + 6           # gap between the label and its value
        stat_row_h = val_offset + val_ink_h + 8   # + gap before the next row's label
        stats_h = stat_rows * stat_row_h + 4

        # Leave room for the top price-axis label, which is centred on chart_top.
        chart_top = header_h + f_axis.size // 2 + 6
        chart_bottom = height - stats_h
        if chart_bottom - chart_top < 90:            # guarantee a usable chart
            chart_bottom = chart_top + 90
        gutter = 64
        plot_box = (pad, chart_top, width - pad - gutter, chart_bottom - (f_axis.size + 6))

        # Traded volume gets a thin strip carved out of the bottom of the chart
        # (capped at 20% of its height) with a small gap above it; the price
        # series then plots in what's left. Skipped for symbols with no volume
        # data (e.g. some indices).
        px0, py0, px1, py1 = plot_box
        volumes = d["volumes"]
        vol_h = int((py1 - py0) * 0.20)
        show_volume = len(volumes) >= 2 and any(v > 0 for v in volumes) and vol_h >= 8
        if show_volume:
            vol_gap = 6
            price_plot_box = (px0, py0, px1, py1 - vol_h - vol_gap)
            volume_box = (px0, py1 - vol_h, px1, py1)
        else:
            price_plot_box = plot_box

        # Y scaling follows the candles. A requested MA may pull the axis out a
        # little so its line is visible, but never far enough to shrink the
        # candles below ~55% of the height; anything past that is clipped and
        # flagged "(off-scale)" in the legend.
        c_lo = min(d["lows"])
        c_hi = max(d["highs"])
        cspan = (c_hi - c_lo) or (abs(c_hi) or 1.0)
        lo, hi = c_lo, c_hi
        ma_vals = [v for seg in d["ma"].values() for _, v in seg]
        if ma_vals:
            limit = cspan * 1.8
            lo = min(c_lo, max(min(ma_vals), c_hi - limit))
            hi = max(c_hi, min(max(ma_vals), c_lo + limit))
        span = (hi - lo) or (abs(hi) or 1.0)
        y_min, y_max = lo - span * 0.06, hi + span * 0.06
        if c_lo >= 0:                    # a price axis should never go negative
            y_min = max(y_min, 0.0)

        # ----------------------------- chart --------------------------- #
        # Gridlines + axis labels first, then the series on top.
        _draw_price_axis(draw, price_plot_box, width - pad, y_min, y_max, f_axis, cur)
        _draw_time_axis(draw, plot_box, d["times"], d["range"], f_axis,
                        4 if narrow else 6)

        if show_volume:
            _draw_volume_bars(draw, volume_box, d["candles"], volumes)

        if chart_type == "line":
            _draw_close_line(image, price_plot_box, d["closes"], y_min, y_max, w_up)
        else:
            _draw_candles(draw, price_plot_box, d["candles"], y_min, y_max)

        if d["ma"]:
            legend_x = price_plot_box[0] + 4
            legend_y = price_plot_box[1] + 2
            for key, label, col in (("ma50", "50-day MA", MA50_COLOR),
                                    ("ma200", "200-day MA", MA200_COLOR)):
                seg = d["ma"].get(key)
                if not seg:
                    continue
                drew = _draw_ma(image, price_plot_box, seg, d["times_naive"], y_min, y_max, col)
                text = label if drew else label + " (off-scale)"
                draw.text((legend_x, legend_y), text, font=f_legend, fill=col)
                legend_x += draw.textlength(text, font=f_legend) + 12

        # --------------------------- stat grid ------------------------- #
        stats_top = chart_bottom + 3
        cell_w = (width - 2 * pad) / stat_cols
        for i, (label, value, color) in enumerate(stat_items):
            r, c = divmod(i, stat_cols)
            cx = pad + c * cell_w
            cy = stats_top + r * stat_row_h
            draw.text((cx, cy), label, font=f_lab, fill=BLACK)
            draw.text((cx, cy + val_offset), value, font=f_val, fill=color)

    @staticmethod
    def _stat_items(d, cur):
        up = d["day_change"] >= 0
        day_col = UP_GREEN if up else DOWN_RED
        return [
            ("Open", _format_price(d["open"], cur), BLACK),
            ("Prev Close", _format_price(d["prev_close"], cur), BLACK),
            ("Day High", _format_price(d["day_high"], cur), BLACK),
            ("Day Low", _format_price(d["day_low"], cur), BLACK),
            ("Day Chg", _signed_price(d["day_change"], cur), day_col),
            ("Day %", _fmt_pct(d["day_pct"]), day_col),
            ("52W High", _format_price(d["year_high"], cur), BLACK),
            ("52W Low", _format_price(d["year_low"], cur), BLACK),
            ("Mkt Cap", _human_number(d["market_cap"]), BLACK),
            ("Volume", _human_number(d["volume"]), BLACK),
            ("P/E", _fmt_num(d["pe"]), BLACK),
            ("EPS", _fmt_num(d["eps"]), BLACK),
            ("Div Yield", _fmt_div_yield(d["div_yield"]), BLACK),
        ]
