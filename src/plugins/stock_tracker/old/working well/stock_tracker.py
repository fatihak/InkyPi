import io
import os
import datetime
import yfinance as yf
import matplotlib.pyplot as plt
from PIL import Image, ImageDraw, ImageFont

# Prevent Matplotlib from attempting to spin up a desktop GUI thread
plt.switch_backend('Agg')

from plugins.base_plugin.base_plugin import BasePlugin

class StockTrackerPlugin(BasePlugin):
    def __init__(self, config):
        super().__init__(config)
        self.width = 800
        self.height = 480
        
        # High-saturation color palette mapped directly to E6 native pigments
        self.COLORS = {
            "bg_pure":   (255, 255, 255), # Clean canvas base
            "text_main": (20, 24, 33),     # Rich graphite for ultra-sharp typography
            "text_mute": (145, 152, 165),  # Muted silver for date metadata
            "red":       (225, 15, 35),    # Vibrant Ruby Red
            "green":     (0, 165, 75),     # Emerald Green
            "yellow":    (245, 185, 0),    # Amber Gold
            "hairline":  (242, 244, 247)   # Faint row separation dividers
        }
        
        self.plugin_dir = os.path.dirname(os.path.realpath(__file__))
        self._resolve_local_plugin_fonts()

    def _resolve_local_plugin_fonts(self):
        """Resolves font file paths from the plugin's local /fonts directory."""
        fonts_dir = os.path.abspath(os.path.join(self.plugin_dir, "fonts"))
        
        # Fixed double .ttf extension bug here
        self.font_bold_path = os.path.join(fonts_dir, "BBCReithSans_Bd.ttf")
        self.font_reg_path = os.path.join(fonts_dir, "BBCReithSans_Rg.ttf")

    def _get_font(self, font_path, size):
        """Helper to safely instantiate TrueType fonts at specific pixel sizes."""
        try:
            if os.path.exists(font_path):
                return ImageFont.truetype(font_path, size)
            else:
                print(f"[StockTracker Warning] Font not found at path: {font_path}. Falling back to default.")
                return ImageFont.load_default()
        except Exception as e:
            print(f"[StockTracker Error] Could not load font {font_path}: {e}")
            return ImageFont.load_default()

    def _get_configured_assets(self, settings):
        """Extracts settings from the HTML form with defaults if left blank."""
        defaults = [
            {"name": "S&P 500", "ticker": "^GSPC"},
            {"name": "Nasdaq 100", "ticker": "^NDX"},
            {"name": "FTSE 100", "ticker": "^FTSE"},
            {"name": "Gold", "ticker": "GC=F"},
            {"name": "Silver", "ticker": "SI=F"}
        ]
        
        assets = []
        if not settings:
            settings = {}

        for i in range(1, 6):
            ticker_key = f"ticker_{i}"
            name_key = f"name_{i}"
            
            ticker = settings.get(ticker_key, "").strip() or defaults[i-1]["ticker"]
            name = settings.get(name_key, "").strip() or defaults[i-1]["name"]
            
            is_metal = any(metal in ticker.upper() for metal in ["GC=F", "SI=F", "GOLD", "SILVER"])
            asset_type = "metal" if is_metal else "index"

            assets.append({
                "name": name,
                "ticker": ticker,
                "type": asset_type
            })
            
        return assets

    def fetch_intraday_data(self, ticker_symbol):
        """Fetches data and extracts floats cleanly using scalar index lookups."""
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
        plt.figure(figsize=(2.4, 0.45), dpi=100)
        
        if is_positive:
            line_color = '#F5B900' if is_metal else '#00A546'
        else:
            line_color = '#E10F23'
            
        plt.plot(prices, color=line_color, linewidth=3.0, antialiased=True)
        plt.axis('off')
        
        buf = io.BytesIO()
        plt.savefig(buf, format='png', bbox_inches='tight', pad_inches=0, transparent=True)
        buf.seek(0)
        plt.close()
        return Image.open(buf).convert("RGBA")

    def generate_image(self, settings, device_config):
        canvas = Image.new("RGB", (self.width, self.height), self.COLORS["bg_pure"])
        draw = ImageDraw.Draw(canvas)
        
        # Dynamic font sizing test
        font_header_sub = self._get_font(self.font_reg_path, 16)
        font_regular    = self._get_font(self.font_reg_path, 30)  # Font size 30 will scale now!
        font_medium     = self._get_font(self.font_bold_path, 22)

        # Load dynamic asset list from user web settings
        assets = self._get_configured_assets(settings)

        # Render Header Section
        date_str = datetime.datetime.now().strftime("%A, %d %B %Y")
        draw.text((45, 20), "FINANCIAL MARKET RADAR", font=font_header_sub, fill=self.COLORS["text_mute"])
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
                
                # Column 1: Asset Identifier Name
                draw.text((45, y_cursor), item["name"], font=font_regular, fill=self.COLORS["text_main"])
                
                # Column 2: Price Label
                val_str = f"{metric['current']:,.2f}"
                draw.text((220, y_cursor), val_str, font=font_medium, fill=self.COLORS["text_main"])
                
                # Column 3: Change Percentage Tag
                sign = "+" if is_pos else ""
                trend_str = f"{sign}{metric['pct']:.2f}%"
                text_color = self.COLORS["yellow"] if (is_metal and is_pos) else (self.COLORS["green"] if is_pos else self.COLORS["red"])
                    
                draw.text((410, y_cursor), trend_str, font=font_medium, fill=text_color)
                
                # Column 4: Extended Intraday Sparkline Layout
                spark = self.render_fluid_sparkline(metric["prices"], is_pos, is_metal)
                spark.thumbnail((190, 42))
                
                spark_x = self.width - 45 - spark.width
                
                mask_channel = spark.split()[3] if spark.mode == 'RGBA' else None
                canvas.paste(spark, (spark_x, y_cursor - 4), mask=mask_channel)
            else:
                draw.text((45, y_cursor), item["name"], font=font_regular, fill=self.COLORS["text_main"])
                draw.text((220, y_cursor), "Offline", font=font_medium, fill=self.COLORS["red"])

        return canvas
    