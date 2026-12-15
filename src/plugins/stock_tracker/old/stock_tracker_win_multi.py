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
        
        self.assets = [
            {"name": "S&P 500", "ticker": "^GSPC", "type": "index"},
            {"name": "Nasdaq 100", "ticker": "^NDX", "type": "index"},
            {"name": "FTSE 100", "ticker": "^FTSE", "type": "index"},
            {"name": "Gold", "ticker": "GC=F", "type": "metal"},
            {"name": "Silver", "ticker": "SI=F", "type": "metal"}
        ]
        
        self._resolve_windows_fonts()

    def _resolve_windows_fonts(self):
        """Maps crisp, native Windows system fonts to bypass the tiny fallback bug."""
        win_font_dir = "C:\\Windows\\Fonts\\"
        
        bold_options = ["arialbd.ttf", "segoeuib.ttf", "trebucbd.ttf"]
        reg_options = ["arial.ttf", "segoeui.ttf", "trebuc.ttf"]
        
        self.font_bold_path = None
        self.font_reg_path = None
        
        for f in bold_options:
            path = os.path.join(win_font_dir, f)
            if os.path.exists(path):
                self.font_bold_path = path
                break
                
        for f in reg_options:
            path = os.path.join(win_font_dir, f)
            if os.path.exists(path):
                self.font_reg_path = path
                break

    def fetch_intraday_data(self, ticker_symbol):
        """Fetches trend data converting array frames directly to flat lists with robust fallbacks."""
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
            
            # FIXED: Extract using a separate list method to completely bypass any hidden Pandas tuple assignments
            val_previous = float(clean_df.values[0])
            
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
        """Generates a borderless line chart tailored to the Spectra 6 display."""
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
        
        # Explicitly force RGBA conversion to prevent channel mismatch exceptions
        return Image.open(buf).convert("RGBA")

    def generate_image(self, settings, device_config):
        """Assembles the high-contrast multi-ticker layout dashboard."""
        canvas = Image.new("RGB", (self.width, self.height), self.COLORS["bg_pure"])
        draw = ImageDraw.Draw(canvas)
        
        # Load the resolved crisp Windows native system fonts
        if self.font_bold_path and self.font_reg_path:
            font_header_sub = ImageFont.truetype(self.font_reg_path, 16)
            font_regular = ImageFont.truetype(self.font_reg_path, 22)        
            font_medium = ImageFont.truetype(self.font_bold_path, 22)    
        else:
            font_regular = font_medium = font_header_sub = ImageFont.load_default()

        # Render Header Section
        date_str = datetime.datetime.now().strftime("%A, %d %B %Y")
        draw.text((45, 20), "FINANCIAL MARKET RADAR", font=font_header_sub, fill=self.COLORS["text_mute"])
        draw.text((self.width - 245, 20), date_str, font=font_header_sub, fill=self.COLORS["text_mute"])
        draw.line([(45, 48), (self.width - 45, 48)], fill=self.COLORS["hairline"], width=2)

        start_y = 110
        row_gap = 70

        for index, item in enumerate(self.assets):
            y_cursor = start_y + (index * row_gap)
            
            if index > 0:
                draw.line([(45, y_cursor - 15), (self.width - 45, y_cursor - 15)], fill=self.COLORS["hairline"], width=1)

            metric = self.fetch_intraday_data(item["ticker"])
            if metric["ok"]:
                is_pos = metric["pct"] >= 0
                is_metal = item["type"] == "metal"
                
                # Column 1: Asset Identifier Name (Left-aligned)
                draw.text((45, y_cursor), item["name"], font=font_regular, fill=self.COLORS["text_main"])
                
                # Column 2: Price Label
                val_str = f"{metric['current']:,.2f}"
                draw.text((220, y_cursor), val_str, font=font_medium, fill=self.COLORS["text_main"])
                
                # Column 3: Change Percentage Tag
                sign = "+" if is_pos else ""
                trend_str = f"{sign}{metric['pct']:.2f}%"
                
                if is_pos:
                    text_color = self.COLORS["yellow"] if is_metal else self.COLORS["green"]
                else:
                    text_color = self.COLORS["red"]
                    
                draw.text((410, y_cursor), trend_str, font=font_medium, fill=text_color)
                
                # Column 4: Extended Intraday Sparkline Layout (Right-aligned)
                spark = self.render_fluid_sparkline(metric["prices"], is_pos, is_metal)
                spark.thumbnail((190, 42))
                
                spark_x = self.width - 45 - spark.width
                
                # FIXED: Extract channel index 3 directly to ensure a pure alpha channel object handles masking
                mask_channel = spark.split()[3]
                canvas.paste(spark, (spark_x, y_cursor - 4), mask=mask_channel)
            else:
                draw.text((45, y_cursor), item["name"], font=font_regular, fill=self.COLORS["text_main"])
                draw.text((220, y_cursor), "Offline", font=font_medium, fill=self.COLORS["red"])

        return canvas
