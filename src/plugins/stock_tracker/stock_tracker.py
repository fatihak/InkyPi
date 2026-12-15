import os
import json
import logging
import yfinance as yf
from PIL import Image, ImageDraw, ImageFont

from plugins.base_plugin.base_plugin import BasePlugin

__version__ = "1.0.1"

logger = logging.getLogger(__name__)

# Absolute paths to ensure file operations work regardless of working directory
PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))
MAP_FILE_PATH = os.path.join(PLUGIN_DIR, "market_map.json")
FONTS_DIR = os.path.join(PLUGIN_DIR, "fonts")
# Remembers the last rendered selection so the settings form can pre-fill it even
# when the plugin has not been saved to a playlist as a named instance.
LAST_SETTINGS_PATH = os.path.join(PLUGIN_DIR, "last_settings.json")

# Maximum ticker rows exposed by settings.html (2 columns x 6 rows)
MAX_TICKERS = 12
GRID_ROWS = 6
# Blank margin on every side of the image, as a fraction of width/height, so the
# layout isn't tucked under the photo-frame edge.
FRAME_INSET = 0.015

# Yahoo Finance period/interval combinations used to pull price history.
# "auto" walks the whole list until one returns data; the others pin a range
# (still with fallbacks so weekends / holidays don't yield an empty chart).
_AUTO_STRATEGIES = [
    {"period": "1d", "interval": "5m"},
    {"period": "2d", "interval": "15m"},
    {"period": "7d", "interval": "30m"},
    {"period": "1mo", "interval": "1d"},
]
CHART_RANGES = {
    "auto": _AUTO_STRATEGIES,
    "1d":  [{"period": "1d",  "interval": "5m"},  {"period": "5d",  "interval": "15m"}],
    "5d":  [{"period": "5d",  "interval": "15m"}, {"period": "1mo", "interval": "1d"}],
    "1mo": [{"period": "1mo", "interval": "1d"},  {"period": "3mo", "interval": "1d"}],
    "3mo": [{"period": "3mo", "interval": "1d"},  {"period": "6mo", "interval": "1d"}],
    "6mo": [{"period": "6mo", "interval": "1d"},  {"period": "1y",  "interval": "1wk"}],
    "1y":  [{"period": "1y",  "interval": "1d"},  {"period": "2y",  "interval": "1wk"}],
}
DEFAULT_CHART_RANGE = "auto"


def _load_font(size, bold=False):
    """Loads a TrueType font at the requested pixel size, preferring the fonts
    bundled in this plugin's ``fonts/`` folder, then common system fonts, and
    only falling back to Pillow's fixed-size bitmap font as a last resort."""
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

    logger.warning("[StockTracker] No TrueType font available; falling back to "
                   "Pillow's fixed-size bitmap font (requested size %s ignored).", size)
    return ImageFont.load_default()


def _draw_right(draw, x_right, y, text, font, fill):
    """Draws text so its right edge sits at x_right (keeps numeric columns aligned)."""
    width = draw.textlength(text, font=font)
    draw.text((x_right - width, y), text, font=font, fill=fill)


CURRENCY_SYMBOLS = {
    "USD": "$", "GBP": "£", "EUR": "€", "JPY": "¥", "CNY": "¥",
    "CHF": "CHF ", "CAD": "C$", "AUD": "A$", "NZD": "NZ$", "HKD": "HK$",
}


def _format_price(price, currency):
    """Formats a quote in its local currency.

    Yahoo reports London-listed shares in pence (currency code ``GBp``); those
    are converted to pounds so e.g. 117.10p shows as ``£1.17``.
    """
    code = (currency or "USD").strip()
    if code == "GBp":
        return f"£{price / 100:,.2f}"
    prefix = CURRENCY_SYMBOLS.get(code.upper())
    if prefix:
        return f"{prefix}{price:,.2f}"
    return f"{price:,.2f} {code.upper()}"


def _draw_arrow(draw, x, top, color, is_up, size=11):
    """Draws a small up/down triangle as a polygon (font-independent)."""
    if is_up:
        pts = [(x, top + size), (x + size, top + size), (x + size / 2, top)]
    else:
        pts = [(x, top), (x + size, top), (x + size / 2, top + size)]
    draw.polygon(pts, fill=color)


def _draw_sparkline(draw, box, prices, is_up):
    """Draws a trend line with a faded gradient fill inside the given bounding box."""
    sx0, sy0, sx1, sy1 = box
    if sx1 - sx0 < 20 or len(prices) < 2:
        return

    min_p, max_p = min(prices), max(prices)
    p_range = max_p - min_p if max_p != min_p else 1

    points = []
    n = len(prices)
    for idx, p in enumerate(prices):
        px = sx0 + int(idx * (sx1 - sx0) / max(n - 1, 1))
        py = sy1 - int((p - min_p) * (sy1 - sy0) / p_range)
        points.append((px, py))

    # x -> y lookup for the vertical gradient fill under the curve
    x_to_y = {}
    for j in range(len(points) - 1):
        x_s, y_s = points[j]
        x_e, y_e = points[j + 1]
        if x_e == x_s:
            x_to_y[x_s] = y_e
            continue
        for px in range(x_s, x_e + 1):
            t = (px - x_s) / (x_e - x_s)
            x_to_y[px] = int(y_s + t * (y_e - y_s))
    x_to_y[points[-1][0]] = points[-1][1]

    base_rgb = (215, 238, 215) if is_up else (238, 215, 215)
    for px in range(sx0, sx1 + 1):
        if px in x_to_y:
            py = x_to_y[px]
            if py < sy1:
                span = sy1 - py
                for step in range(span):
                    factor = step / max(span, 1)
                    r = int(base_rgb[0] + factor * (255 - base_rgb[0]))
                    g = int(base_rgb[1] + factor * (255 - base_rgb[1]))
                    b = int(base_rgb[2] + factor * (255 - base_rgb[2]))
                    draw.point((px, py + step), fill=(r, g, b))

    line_color = (0, 100, 0) if is_up else (150, 0, 0)
    draw.line(points, fill=line_color, width=2)
    end = points[-1]
    draw.ellipse([end[0] - 3, end[1] - 3, end[0] + 3, end[1] + 3], fill=line_color)


def ensure_market_map_exists():
    """Checks if market_map.json exists and contains data; if not, triggers generation."""
    if not os.path.exists(MAP_FILE_PATH) or os.path.getsize(MAP_FILE_PATH) < 200:
        logger.info("[StockTracker] market_map.json missing or invalid. Building library...")
        try:
            from .build_market_map import generate_market_map
            generate_market_map(MAP_FILE_PATH)
        except ImportError:
            try:
                import build_market_map
                build_market_map.generate_market_map(MAP_FILE_PATH)
            except Exception as e:
                logger.error(f"[StockTracker] Failed to import/run build_market_map: {e}")
        except Exception as e:
            logger.error(f"[StockTracker] Failed to generate market map: {e}")


# Run check on module load
ensure_market_map_exists()


class StockTracker(BasePlugin):
    """StockTracker plugin for displaying market tickers, company names, and quotes on InkyPi."""

    def __init__(self, plugin_config=None):
        if hasattr(super(), "__init__"):
            try:
                super().__init__(plugin_config)
            except TypeError:
                super().__init__()
        self.config = plugin_config or {}

    def generate_settings_template(self):
        """Defines default settings template for InkyPi Web UI supporting multi-stock input."""
        template_params = super().generate_settings_template()

        # Pre-fill the form with the last rendered selection (dev / unsaved flow).
        last_rows = {}
        try:
            if os.path.exists(LAST_SETTINGS_PATH):
                with open(LAST_SETTINGS_PATH, "r", encoding="utf-8") as f:
                    last_rows = json.load(f)
        except Exception as e:
            logger.debug(f"[StockTracker] Could not read last_settings.json: {e}")
        template_params["stock_last"] = last_rows if isinstance(last_rows, dict) else {}

        return template_params

    def _save_last_settings(self, symbol_pairs, layout="6", chart_range=DEFAULT_CHART_RANGE):
        """Persists the current selection to last_settings.json for form pre-fill."""
        rows = {"layout": layout, "chart_range": chart_range}
        for i, (symbol, name) in enumerate(symbol_pairs, start=1):
            rows[f"ticker_{i}"] = symbol
            rows[f"name_{i}"] = name
        try:
            with open(LAST_SETTINGS_PATH, "w", encoding="utf-8") as f:
                json.dump(rows, f, indent=2, ensure_ascii=False)
        except Exception as e:
            logger.debug(f"[StockTracker] Could not write last_settings.json: {e}")

    def _parse_symbol_settings(self, settings):
        """Returns a positional list of (symbol, display_name) tuples.

        Reads the numbered ``ticker_N`` / ``name_N`` fields produced by
        settings.html. Blank rows in the middle are kept as ``("", "")`` so a
        deliberately empty slot (e.g. to make the second column start on a fresh
        row) holds its position; trailing blanks are dropped. Falls back to a
        legacy comma-separated ``symbols`` string, then to a sensible default.
        """
        pairs = []

        if isinstance(settings, dict):
            indices = sorted(
                int(key.split("_", 1)[1])
                for key in settings
                if key.startswith("ticker_") and key.split("_", 1)[1].isdigit()
            )
            if indices:
                for i in range(1, max(indices) + 1):
                    symbol = str(settings.get(f"ticker_{i}", "")).strip()
                    name = str(settings.get(f"name_{i}", "")).strip()
                    pairs.append((symbol, name))
                while pairs and not pairs[-1][0]:
                    pairs.pop()

            if not any(sym for sym, _ in pairs):
                pairs = []
                raw = settings.get("symbols")
                if isinstance(raw, str):
                    pairs = [(s.strip(), "") for s in raw.split(",") if s.strip()]
                elif isinstance(raw, list):
                    pairs = [(str(s).strip(), "") for s in raw if str(s).strip()]

        if not any(sym for sym, _ in pairs):
            pairs = [("^GSPC", "S&P 500 Index")]

        return pairs[:MAX_TICKERS]

    def get_company_name(self, symbol):
        """Looks up company name from market_map.json or falls back to yfinance info."""
        symbol_upper = symbol.strip().upper()

        try:
            if os.path.exists(MAP_FILE_PATH):
                with open(MAP_FILE_PATH, "r", encoding="utf-8") as f:
                    market_map = json.load(f)
                    for item in market_map:
                        item_symbol = (item.get("s") or item.get("symbol") or "").upper()
                        if item_symbol == symbol_upper:
                            return item.get("n") or item.get("name") or symbol_upper
        except Exception as e:
            logger.debug(f"[StockTracker] Could not read market map for name lookup: {e}")

        try:
            ticker = yf.Ticker(symbol_upper)
            info = ticker.info
            name = info.get("shortName") or info.get("longName")
            if name:
                return name
        except Exception as e:
            logger.debug(f"[StockTracker] yfinance name lookup failed for {symbol_upper}: {e}")

        return symbol_upper

    def fetch_stock_history(self, symbol, display_name="", chart_range=DEFAULT_CHART_RANGE):
        """Fetches price history for ``symbol`` over the requested range.

        ``chart_range`` is one of the keys in ``CHART_RANGES`` ("auto", "1d",
        "5d", "1mo", "3mo", "6mo", "1y"). Each choice carries its own fallbacks,
        and "auto" as a final safety net, so an empty result is rare.
        """
        symbol = symbol.strip()
        strategies = list(CHART_RANGES.get(chart_range, _AUTO_STRATEGIES))
        if chart_range != "auto":
            strategies += _AUTO_STRATEGIES

        hist = None
        ticker = None
        for strat in strategies:
            try:
                ticker = yf.Ticker(symbol)
                hist = ticker.history(period=strat["period"], interval=strat["interval"])
                if not hist.empty and len(hist) > 2:
                    break
            except Exception as e:
                logger.debug(f"[StockTracker] Strategy {strat} failed for {symbol}: {e}")

        if hist is None or hist.empty:
            return None

        # Currency the quote is reported in (e.g. USD, EUR, GBP; "GBp" = UK pence).
        currency = "USD"
        try:
            meta_currency = ticker.get_history_metadata().get("currency")
            if meta_currency:
                currency = meta_currency
        except Exception as e:
            logger.debug(f"[StockTracker] Could not read currency for {symbol}: {e}")

        try:
            prices = hist['Close'].dropna().tolist()
            if not prices:
                return None

            # Change is measured across the whole fetched window, so the figure
            # matches the span the sparkline draws (start point -> latest point).
            current_price = prices[-1]
            start_price = prices[0] if len(prices) > 1 else current_price
            change = current_price - start_price
            percent_change = (change / start_price) * 100 if start_price else 0.0
            company_name = display_name.strip() or self.get_company_name(symbol)

            return {
                "symbol": symbol.upper(),
                "name": company_name,
                "price": current_price,
                "change": change,
                "percent_change": percent_change,
                "currency": currency,
                "trend": prices
            }
        except Exception as e:
            logger.error(f"[StockTracker] Error processing history for {symbol}: {e}")
            return None

    def _draw_cell(self, draw, box, stock, fonts, wide):
        """Renders a single stock inside the bounding box ``(x0, y0, x1, y1)``.

        ``wide`` (single-column layout) puts ticker / price / % on one line with
        the company name below and a sparkline on the right. Otherwise a compact
        two-line cell is drawn (ticker + price, then name + % arrow) with no
        sparkline, so two columns fit side by side.
        """
        x0, y0, x1, y1 = box
        f_ticker, f_value, f_change, f_name = fonts
        pad = 12

        is_up = stock["change"] >= 0
        color = (0, 120, 0) if is_up else (180, 0, 0)
        price_text = _format_price(stock["price"], stock.get("currency"))
        pct_text = f"{stock['percent_change']:+.2f}%"
        name = stock["name"] or stock["symbol"]

        if wide:
            line_y = y0 + max((y1 - y0 - 46) // 2, 4)
            name_y = line_y + 26

            draw.text((x0 + 13, line_y), stock["symbol"], fill=(0, 0, 0), font=f_ticker)
            _draw_right(draw, x0 + 240, line_y, price_text, f_value, (0, 0, 0))
            _draw_right(draw, x0 + 390, line_y, pct_text, f_change, color)

            arrow_x = x0 + 390 - draw.textlength(pct_text, font=f_change) - 19
            _draw_arrow(draw, arrow_x, line_y + 3, color, is_up)

            if len(name) > 36:
                name = name[:34].rstrip() + "…"
            draw.text((x0 + 13, name_y), name, fill=(0, 0, 0), font=f_name)

            spark_x1 = x1 - 30
            spark_x0 = spark_x1 - int((spark_x1 - (x0 + 370)) * 0.8)
            _draw_sparkline(draw, (spark_x0, y0 + 8, spark_x1, y1 - 10), stock["trend"], is_up)
        else:
            # Compact two-line cell with a small sparkline on the right.
            spark_x1 = x1 - 8
            spark_x0 = spark_x1 - 108
            text_right = spark_x0 - 12   # keep price / % clear of the graph

            top_y = y0 + max((y1 - y0 - 44) // 2, 4)
            bot_y = top_y + 24

            draw.text((x0 + pad, top_y), stock["symbol"], fill=(0, 0, 0), font=f_ticker)
            _draw_right(draw, text_right, top_y, price_text, f_value, (0, 0, 0))

            _draw_right(draw, text_right, bot_y, pct_text, f_change, color)
            arrow_x = text_right - draw.textlength(pct_text, font=f_change) - 19
            _draw_arrow(draw, arrow_x, bot_y + 3, color, is_up)

            name_limit = max(int((arrow_x - (x0 + pad) - 8) / (f_name.size * 0.55)), 6)
            if len(name) > name_limit:
                name = name[:name_limit - 1].rstrip() + "…"
            draw.text((x0 + pad, bot_y), name, fill=(0, 0, 0), font=f_name)

            _draw_sparkline(draw, (spark_x0, y0 + 10, spark_x1, y1 - 10), stock["trend"], is_up)

    def generate_image(self, settings, device_config=None):
        """Renders the selected tickers in a 1-column (6) or 2-column (12) grid."""
        symbol_pairs = self._parse_symbol_settings(settings)

        layout = "6"
        chart_range = DEFAULT_CHART_RANGE
        if isinstance(settings, dict):
            layout = "12" if str(settings.get("layout", "6")).strip() == "12" else "6"
            chart_range = str(settings.get("chart_range", DEFAULT_CHART_RANGE)).strip()
            if chart_range not in CHART_RANGES:
                chart_range = DEFAULT_CHART_RANGE
        self._save_last_settings(symbol_pairs, layout, chart_range)

        columns = 2 if layout == "12" else 1
        max_items = columns * GRID_ROWS

        width = 800
        height = 480
        if device_config and hasattr(device_config, "get_resolution"):
            width, height = device_config.get_resolution()

        # Everything is drawn onto an inner canvas inset FRAME_INSET on every side,
        # then pasted centred onto a white full-size image, so nothing sits under
        # the bezel of the physical photo frame.
        canvas = Image.new("RGB", (width, height), color=(255, 255, 255))
        mx = round(width * FRAME_INSET)
        my = round(height * FRAME_INSET)
        width, height = width - 2 * mx, height - 2 * my
        image = Image.new("RGB", (width, height), color=(255, 255, 255))
        draw = ImageDraw.Draw(image)

        font_header = _load_font(18, bold=True)
        font_ticker = _load_font(18, bold=True)
        font_value = _load_font(18)
        font_change = _load_font(18, bold=True)
        font_name = _load_font(17 if columns == 1 else 15)
        fonts = (font_ticker, font_value, font_change, font_name)

        # Header Bar
        draw.rectangle([(0, 0), (width, 45)], fill=(0, 0, 0))
        draw.text((20, 11), "STOCK MARKET OVERVIEW", fill=(255, 255, 255), font=font_header)

        # Keep each ticker in its own slot (blank rows hold their place), so the
        # second column starts wherever the user left the gap.
        cells = []
        for idx, (symbol, name) in enumerate(symbol_pairs[:max_items]):
            if not symbol:
                continue
            data = self.fetch_stock_history(symbol, display_name=name, chart_range=chart_range)
            if data:
                cells.append((idx, data))

        if not cells:
            draw.text((20, height // 2), "No valid stock data loaded.", fill=(255, 0, 0), font=font_value)
            canvas.paste(image, (mx, my))
            return canvas

        start_y = 55
        grid_left = 10
        grid_height = height - start_y - 10
        row_height = grid_height // GRID_ROWS
        col_width = (width - 2 * grid_left) // columns
        wide = columns == 1

        for idx, stock in cells:
            col = idx // GRID_ROWS
            row = idx % GRID_ROWS
            cx0 = grid_left + col * col_width
            cy0 = start_y + row * row_height
            box = (cx0, cy0, cx0 + col_width, cy0 + row_height)

            self._draw_cell(draw, box, stock, fonts, wide)

            # Row separator
            draw.line([(cx0 + 12, cy0 + row_height - 3), (cx0 + col_width - 12, cy0 + row_height - 3)],
                      fill=(210, 210, 210), width=1)

        # Divider between the two columns
        if columns == 2:
            mid_x = grid_left + col_width
            draw.line([(mid_x, start_y + 4), (mid_x, height - 12)], fill=(200, 200, 200), width=1)

        canvas.paste(image, (mx, my))
        return canvas


def get_market_map_data():
    """Helper method called by web UI endpoints to populate search auto-complete."""
    ensure_market_map_exists()
    try:
        with open(MAP_FILE_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        logger.error(f"[StockTracker] Could not read market_map.json: {e}")
        return []
