import os
import json
import logging
import yfinance as yf
from PIL import Image, ImageDraw, ImageFont

from plugins.base_plugin.base_plugin import BasePlugin

logger = logging.getLogger(__name__)

# Absolute paths to ensure file operations work regardless of working directory
PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))
MAP_FILE_PATH = os.path.join(PLUGIN_DIR, "market_map.json")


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
        template_params['symbols'] = {
            "required": True,
            "default": "^GSPC, AAPL, NVDA, TSLA, MSFT",
            "type": "string",
            "description": "Comma-separated list of stock symbols from fuzzy search"
        }
        return template_params

    def get_company_name(self, symbol):
        """Looks up company name from market_map.json or falls back to yfinance info."""
        symbol_upper = symbol.strip().upper()
        
        try:
            if os.path.exists(MAP_FILE_PATH):
                with open(MAP_FILE_PATH, "r", encoding="utf-8") as f:
                    market_map = json.load(f)
                    for item in market_map:
                        if item.get("symbol", "").upper() == symbol_upper:
                            return item.get("name", symbol_upper)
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

    def fetch_stock_history(self, symbol):
        """Fetches high-density historical price data using robust intraday/daily fallbacks."""
        symbol = symbol.strip()
        strategies = [
            {"period": "1d", "interval": "5m"},
            {"period": "2d", "interval": "15m"},
            {"period": "7d", "interval": "30m"},
            {"period": "1mo", "interval": "1d"}
        ]

        hist = None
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

        try:
            prices = hist['Close'].dropna().tolist()
            if not prices:
                return None

            current_price = prices[-1]
            prev_price = prices[-2] if len(prices) > 1 else current_price
            change = current_price - prev_price
            percent_change = (change / prev_price) * 100 if prev_price else 0.0
            company_name = self.get_company_name(symbol)

            return {
                "symbol": symbol.upper(),
                "name": company_name,
                "price": current_price,
                "change": change,
                "percent_change": percent_change,
                "trend": prices
            }
        except Exception as e:
            logger.error(f"[StockTracker] Error processing history for {symbol}: {e}")
            return None

    def generate_image(self, settings, device_config=None):
        """Renders stock rows with size 20 fonts, increased spacing, faded shading, and trend arrows."""
        raw_symbols = settings.get("symbols", "^GSPC, AAPL, NVDA, TSLA, MSFT") if isinstance(settings, dict) else "^GSPC, AAPL, NVDA, TSLA, MSFT"
        
        if isinstance(raw_symbols, str):
            symbols_list = [s.strip() for s in raw_symbols.split(",") if s.strip()]
        elif isinstance(raw_symbols, list):
            symbols_list = raw_symbols
        else:
            symbols_list = ["^GSPC"]

        width = 800
        height = 480
        if device_config and hasattr(device_config, "get_resolution"):
            width, height = device_config.get_resolution()

        image = Image.new("RGB", (width, height), color=(255, 255, 255))
        draw = ImageDraw.Draw(image)

        try:
            font_title = ImageFont.truetype("arial.ttf", 22)
            font_ticker = ImageFont.truetype("arial.ttf", 20)
            font_name = ImageFont.truetype("arial.ttf", 20)
            font_sub = ImageFont.truetype("arial.ttf", 20)
        except IOError:
            font_title = font_ticker = font_name = font_sub = ImageFont.load_default()

        # Header Bar
        draw.rectangle([(0, 0), (width, 45)], fill=(0, 0, 0))
        draw.text((20, 10), "STOCK MARKET OVERVIEW", fill=(255, 255, 255), font=font_title)

        stocks_data = []
        for sym in symbols_list[:5]:
            data = self.fetch_stock_history(sym)
            if data:
                stocks_data.append(data)

        if not stocks_data:
            draw.text((20, height // 2), "No valid stock data loaded.", fill=(255, 0, 0), font=font_sub)
            return image

        start_y = 55
        available_height = height - start_y - 20
        row_height = available_height // max(len(stocks_data), 1)

        for i, stock in enumerate(stocks_data):
            y = start_y + (i * row_height)

            # Row separator line
            draw.line([(20, y + row_height - 5), (width - 20, y + row_height - 5)], fill=(210, 210, 210), width=1)

            # Ticker & Company Name with increased vertical spacing
            draw.text((25, y + 4), stock["symbol"], fill=(0, 0, 0), font=font_ticker)
            
            display_name = stock["name"]
            if len(display_name) > 18:
                display_name = display_name[:16] + "..."
            draw.text((25, y + 30), display_name, fill=(100, 100, 100), font=font_name)

            # Price Info
            draw.text((180, y + 17), f"${stock['price']:.2f}", fill=(0, 0, 0), font=font_sub)

            # Trend Arrow & Percentage Change
            is_positive = stock["change"] >= 0
            trend_symbol = "▲" if is_positive else "▼"
            change_color = (0, 120, 0) if is_positive else (180, 0, 0)
            change_str = f"{trend_symbol} {stock['percent_change']:+.2f}%"
            draw.text((290, y + 17), change_str, fill=change_color, font=font_sub)

            # Reduced Graph Width (~20% narrower) & Adjusted X offset
            original_x0 = 370
            max_x1 = width - 30
            total_graph_width = max_x1 - original_x0
            reduced_width = int(total_graph_width * 0.8)
            
            spark_x0 = max_x1 - reduced_width
            spark_x1 = max_x1
            spark_y0 = y + 8
            spark_y1 = y + row_height - 10

            if spark_x1 > spark_x0 and len(stock["trend"]) > 1:
                prices = stock["trend"]
                min_p, max_p = min(prices), max(prices)
                p_range = max_p - min_p if max_p != min_p else 1

                points = []
                num_pts = len(prices)
                for idx, p in enumerate(prices):
                    px = spark_x0 + int(idx * (spark_x1 - spark_x0) / max(num_pts - 1, 1))
                    py = spark_y1 - int((p - min_p) * (spark_y1 - spark_y0) / p_range)
                    points.append((px, py))

                # Build x-to-y lookup for vertical gradient fading fill under curve
                x_to_y = {}
                for j in range(len(points) - 1):
                    x_s, y_s = points[j]
                    x_e, y_e = points[j+1]
                    if x_e == x_s:
                        x_to_y[x_s] = y_e
                        continue
                    for px in range(x_s, x_e + 1):
                        t = (px - x_s) / (x_e - x_s)
                        x_to_y[px] = int(y_s + t * (y_e - y_s))
                x_to_y[points[-1][0]] = points[-1][1]

                # Tint base color near curve, fading smoothly down to white background
                base_rgb = (215, 238, 215) if is_positive else (238, 215, 215)
                
                for px in range(spark_x0, spark_x1 + 1):
                    if px in x_to_y:
                        py = x_to_y[px]
                        if py < spark_y1:
                            span = spark_y1 - py
                            for step in range(span):
                                factor = step / max(span, 1)
                                r = int(base_rgb[0] + factor * (255 - base_rgb[0]))
                                g = int(base_rgb[1] + factor * (255 - base_rgb[1]))
                                b = int(base_rgb[2] + factor * (255 - base_rgb[2]))
                                draw.point((px, py + step), fill=(r, g, b))

                # Sparkline Line & Endpoint Dot
                line_color = (0, 100, 0) if is_positive else (150, 0, 0)
                draw.line(points, fill=line_color, width=2)
                draw.ellipse([points[-1][0]-3, points[-1][1]-3, points[-1][0]+3, points[-1][1]+3], fill=line_color)

        return image


def get_market_map_data():
    """Helper method called by web UI endpoints to populate search auto-complete."""
    ensure_market_map_exists()
    try:
        with open(MAP_FILE_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        logger.error(f"[StockTracker] Could not read market_map.json: {e}")
        return []