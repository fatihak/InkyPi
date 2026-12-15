import io
import os
import json
import datetime
import numpy as np
import yfinance as yf
import matplotlib.pyplot as plt
import matplotlib.colors as mcolors
from PIL import Image, ImageDraw, ImageFont, ImageFilter
from build_market_map import generate_market_map  # Import builder module

plt.switch_backend('Agg')

from plugins.base_plugin.base_plugin import BasePlugin

class StockTrackerPlugin(BasePlugin):
    """
    InkyPi Stock & Market Tracker Plugin
    """

    def __init__(self, config):
        super().__init__(config)
        self.plugin_dir = os.path.dirname(os.path.realpath(__file__))
        
        # Define path for static JSON library inside plugin's web static directory
        self.map_json_path = os.path.join(self.plugin_dir, "market_map.json")
        
        # Generate the library at startup if missing
        if not os.path.exists(self.map_json_path):
            try:
                generate_market_map(self.map_json_path)
            except Exception as e:
                print(f"Failed to generate market library on startup: {e}")    
    def __init__(self, config):
        super().__init__(config)
        self.width = 800
        self.height = 480
        
        self.COLORS = {
            "bg_pure":   (255, 255, 255),
            "text_main": (20, 24, 33),
            "text_mute": (145, 152, 165),
            "red":       (225, 15, 35),
            "green":     (0, 165, 75),
            "yellow":    (245, 185, 0),
            "hairline":  (242, 244, 247)
        }
        
        self.plugin_dir = os.path.dirname(os.path.realpath(__file__))
        self._resolve_local_plugin_fonts()

    def _resolve_local_plugin_fonts(self):
        fonts_dir = os.path.abspath(os.path.join(self.plugin_dir, "fonts"))
        self.font_bold_path = os.path.join(fonts_dir, "BBCReithSans_Bd.ttf")
        self.font_reg_path = os.path.join(fonts_dir, "BBCReithSans_Rg.ttf")

    def _get_font(self, font_path, size):
        try:
            if os.path.exists(font_path):
                return ImageFont.truetype(font_path, size)
            return ImageFont.load_default()
        except Exception:
            return ImageFont.load_default()

    def _draw_trend_triangle(self, draw, x, y, is_positive, color):
        size = 10
        if is_positive:
            points = [(x, y + size), (x + size // 2, y), (x + size, y + size)]
        else:
            points = [(x, y), (x + size // 2, y + size), (x + size, y)]
        draw.polygon(points, fill=color)

    def search_markets_api(self, query):
        """
        Runs server-side on the Raspberry Pi to perform fast, proxy-free searches
        using yfinance search mechanisms.
        """
        if not query or len(query.strip()) < 2:
            return []

        clean_q = query.strip()
        results = []

        try:
            # yfinance direct Ticker Search API
            search_results = yf.Search(clean_q, max_results=8).quotes
            for item in search_results:
                symbol = item.get("symbol", "")
                shortname = item.get("shortname") or item.get("longname") or symbol
                exch = item.get("dispExchange") or item.get("exchange") or ""
                
                if symbol:
                    results.append({
                        "symbol": symbol,
                        "name": shortname,
                        "exchange": exch
                    })
        except Exception:
            pass

        # Fallback manual resolution if search yields no direct hits for UK shorthand
        if not results:
            aliases = {
                "diageo": {"symbol": "DGE.L", "name": "Diageo plc", "exchange": "LSE"},
                "diagio": {"symbol": "DGE.L", "name": "Diageo plc", "exchange": "LSE"},
                "rio tinto": {"symbol": "RIO.L", "name": "Rio Tinto plc", "exchange": "LSE"},
                "rio": {"symbol": "RIO.L", "name": "Rio Tinto plc", "exchange": "LSE"},
                "vwrp": {"symbol": "VWRP.L", "name": "Vanguard FTSE All-World (Acc)", "exchange": "LSE"},
                "vwrl": {"symbol": "VWRL.L", "name": "Vanguard FTSE All-World (Dist)", "exchange": "LSE"},
                "vuag": {"symbol": "VUAG.L", "name": "Vanguard S&P 500 (Acc)", "exchange": "LSE"}
            }
            match = aliases.get(clean_q.lower())
            if match:
                results.append(match)

        return results

    def _fuzzy_resolve_ticker(self, user_input):
        aliases = {
            "diageo": "DGE.L", "diagio": "DGE.L", "rio tinto": "RIO.L", "rio": "RIO.L",
            "vwrp": "VWRP.L", "vwrl": "VWRL.L", "vuag": "VUAG.L", "shell": "SHEL.L",
            "apple": "AAPL", "s&p": "^GSPC", "gold": "GC=F"
        }
        clean_input = user_input.strip().lower()
        if clean_input in aliases:
            return aliases[clean_input]
        return user_input.strip().upper()

    def _get_configured_assets(self, settings):
        defaults = [
            {"name": "Vanguard All-World", "ticker": "VWRP.L"},
            {"name": "Diageo plc", "ticker": "DGE.L"},
            {"name": "Rio Tinto", "ticker": "RIO.L"},
            {"name": "S&P 500", "ticker": "^GSPC"},
            {"name": "Gold", "ticker": "GC=F"}
        ]
        
        assets = []
        if not settings:
            settings = {}

        for i in range(1, 6):
            raw_ticker = settings.get(f"ticker_{i}", "").strip() or defaults[i-1]["ticker"]
            name = settings.get(f"name_{i}", "").strip() or defaults[i-1]["name"]
            
            ticker = self._fuzzy_resolve_ticker(raw_ticker)
            is_metal = any(m in ticker for m in ["GC=F", "SI=F", "GOLD", "SILVER"])
            
            assets.append({
                "name": name,
                "ticker": ticker,
                "type": "metal" if is_metal else "general"
            })
            
        return assets

    def fetch_intraday_data(self, ticker_symbol):
        try:
            ticker = yf.Ticker(ticker_symbol)
            df = ticker.history(period="1d", interval="5m")
            
            if df.empty or len(df) < 3:
                df = ticker.history(period="2d", interval="15m")
            if df.empty or len(df) < 3:
                df = ticker.history(period="7d", interval="30m")
            if df.empty or len(df) < 3:
                df = ticker.history(period="1mo", interval="1d")

            clean_df = df['Close'].dropna()
            prices_series = [float(p) for p in clean_df.to_numpy().tolist()]
            
            if not prices_series or len(prices_series) < 2:
                return {"ok": False}

            val_current = float(prices_series[-1])
            val_previous = float(clean_df.iloc[0])
            
            if val_previous == 0:
                return {"ok": False}
                
            delta_calculation = ((val_current - val_previous) / val_previous) * 100.0
            
            return {
                "prices": prices_series, 
                "current": val_current, 
                "pct": float(delta_calculation), 
                "ok": True
            }
        except Exception:
            return {"ok": False}

    def render_fluid_sparkline(self, prices, is_positive, is_metal):
        hex_color = '#F5B900' if (is_positive and is_metal) else ('#00A546' if is_positive else '#E10F23')

        w_px, h_px = 360, 80
        dpi = 100
        fig, ax = plt.subplots(figsize=(w_px/dpi, h_px/dpi), dpi=dpi)
        fig.patch.set_alpha(0.0)
        ax.patch.set_alpha(0.0)

        x = np.arange(len(prices))
        y = np.array(prices)

        y_min = y.min()
        ax.fill_between(x, y, y_min, color=hex_color, alpha=0.12, edgecolor='none')
        ax.plot(x, y, color=hex_color, linewidth=1.5, antialiased=True)
        
        plt.axis('off')
        fig.subplots_adjust(left=0, right=1, bottom=0, top=1)

        buf = io.BytesIO()
        plt.savefig(buf, format='png', bbox_inches='tight', pad_inches=0, transparent=True, dpi=dpi)
        buf.seek(0)
        plt.close(fig)

        graph_img = Image.open(buf).convert("RGBA")

        shadow_canvas = Image.new("RGBA", (graph_img.width + 10, graph_img.height + 10), (0, 0, 0, 0))
        alpha_mask = graph_img.split()[3]
        shadow_shape = Image.new("RGBA", graph_img.size, (20, 24, 33, 70))
        
        shadow_canvas.paste(shadow_shape, (3, 4), mask=alpha_mask)
        shadow_canvas = shadow_canvas.filter(ImageFilter.GaussianBlur(radius=2.5))
        shadow_canvas.paste(graph_img, (0, 0), mask=graph_img)

        return shadow_canvas

    def generate_image(self, settings, device_config):
        canvas = Image.new("RGB", (self.width, self.height), self.COLORS["bg_pure"])
        draw = ImageDraw.Draw(canvas)
        
        font_header_sub = self._get_font(self.font_reg_path, 16)
        font_regular    = self._get_font(self.font_reg_path, 20)
        font_medium     = self._get_font(self.font_bold_path, 20)

        assets = self._get_configured_assets(settings)

        date_str = datetime.datetime.now().strftime("%A, %d %B %Y")
        draw.text((45, 20), "GLOBAL MARKET RADAR", font=font_header_sub, fill=self.COLORS["text_mute"])
        draw.text((self.width - 245, 20), date_str, font=font_header_sub, fill=self.COLORS["text_mute"])
        draw.line([(45, 48), (self.width - 45, 48)], fill=self.COLORS["hairline"], width=2)

        start_y = 110
        row_gap = 70

        for index, item in enumerate(assets):
            y_cursor = start_y + (index * row_gap)
            
            if index > 0:
                draw.line([(45, y_cursor - 15), (self.width - 45, y_cursor - 15)], fill=self.COLORS["hairline"], width=1)

            metric = self.fetch_intraday_data(item["ticker"])
            
            if metric["ok"]:
                is_pos = metric["pct"] >= 0
                is_metal = item["type"] == "metal"
                
                draw.text((45, y_cursor), item["name"], font=font_regular, fill=self.COLORS["text_main"])
                
                val_str = f"{metric['current']:,.2f}"
                draw.text((250, y_cursor), val_str, font=font_medium, fill=self.COLORS["text_main"])
                
                trend_color = self.COLORS["yellow"] if (is_metal and is_pos) else (self.COLORS["green"] if is_pos else self.COLORS["red"])
                
                self._draw_trend_triangle(draw, 410, y_cursor + 6, is_pos, trend_color)
                
                sign = "+" if is_pos else ""
                trend_str = f"{sign}{metric['pct']:.2f}%"
                draw.text((428, y_cursor), trend_str, font=font_medium, fill=trend_color)
                
                spark = self.render_fluid_sparkline(metric["prices"], is_pos, is_metal)
                spark.thumbnail((180, 44))
                
                spark_x = self.width - 45 - spark.width
                mask_channel = spark.split()[3] if spark.mode == 'RGBA' else None
                canvas.paste(spark, (spark_x, y_cursor - 6), mask=mask_channel)
            else:
                draw.text((45, y_cursor), item["name"], font=font_regular, fill=self.COLORS["text_main"])
                draw.text((250, y_cursor), "Offline", font=font_medium, fill=self.COLORS["red"])

        return canvas