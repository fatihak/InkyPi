import io
import os
import datetime
import yfinance as yf
import matplotlib.pyplot as plt
from PIL import Image, ImageDraw, ImageFont

# Prevent Matplotlib from attempting to spin up a desktop GUI thread
plt.switch_backend("Agg")

from plugins.base_plugin.base_plugin import BasePlugin


class StockTrackerPlugin(BasePlugin):

    def __init__(self, config):
        super().__init__(config)

        # =========================================================
        # DISPLAY
        # =========================================================

        self.width = 800
        self.height = 480

        # =========================================================
        # COLOURS
        # =========================================================

        self.COLORS = {
            "bg_pure":   (255, 255, 255),
            "text_main": (20, 24, 33),
            "text_mute": (145, 152, 165),
            "red":       (225, 15, 35),
            "green":     (0, 165, 75),
            "yellow":    (245, 185, 0),
            "hairline":  (235, 238, 242)
        }

        # =========================================================
        # MARKETS
        # =========================================================

        self.assets = [
            {
                "name": "S&P 500",
                "ticker": "^GSPC",
                "type": "index"
            },
            {
                "name": "Nasdaq 100",
                "ticker": "^NDX",
                "type": "index"
            },
            {
                "name": "FTSE 100",
                "ticker": "^FTSE",
                "type": "index"
            },
            {
                "name": "Gold",
                "ticker": "GC=F",
                "type": "metal"
            },
            {
                "name": "Silver",
                "ticker": "SI=F",
                "type": "metal"
            }
        ]

        # =========================================================
        # FONT PATHS
        #
        # We are running on Windows during development, but the
        # code also works on Raspberry Pi/Linux.
        # =========================================================

        self.font_bold_path = self.find_font(
            bold=True
        )

        self.font_regular_path = self.find_font(
            bold=False
        )

        print(
            "StockTrackerPlugin: Bold font = "
            + str(self.font_bold_path)
        )

        print(
            "StockTrackerPlugin: Regular font = "
            + str(self.font_regular_path)
        )

    # =============================================================
    # FIND A FONT
    # =============================================================

    def find_font(self, bold=False):

        if bold:

            filenames = [
                "DejaVuSans-Bold.ttf",
                "Arial Bold.ttf",
                "arialbd.ttf",
                "LiberationSans-Bold.ttf"
            ]

        else:

            filenames = [
                "DejaVuSans.ttf",
                "Arial.ttf",
                "arial.ttf",
                "LiberationSans-Regular.ttf"
            ]

        # ---------------------------------------------------------
        # 1. Font directory inside plugin
        # ---------------------------------------------------------

        plugin_dir = os.path.dirname(
            os.path.abspath(__file__)
        )

        for filename in filenames:

            path = os.path.join(
                plugin_dir,
                "fonts",
                filename
            )

            if os.path.isfile(path):

                print(
                    "StockTrackerPlugin: Found font: "
                    + path
                )

                return path

        # ---------------------------------------------------------
        # 2. Font directory beside plugin script
        # ---------------------------------------------------------

        for filename in filenames:

            path = os.path.join(
                plugin_dir,
                filename
            )

            if os.path.isfile(path):

                print(
                    "StockTrackerPlugin: Found font: "
                    + path
                )

                return path

        # ---------------------------------------------------------
        # 3. Windows Fonts directory
        # ---------------------------------------------------------

        windows_fonts = os.path.join(
            os.environ.get(
                "WINDIR",
                r"C:\Windows"
            ),
            "Fonts"
        )

        if os.path.isdir(windows_fonts):

            for filename in filenames:

                path = os.path.join(
                    windows_fonts,
                    filename
                )

                if os.path.isfile(path):

                    print(
                        "StockTrackerPlugin: Found Windows font: "
                        + path
                    )

                    return path

        # ---------------------------------------------------------
        # 4. Linux / Raspberry Pi font directories
        # ---------------------------------------------------------

        linux_font_directories = [
            "/usr/share/fonts/truetype/dejavu",
            "/usr/share/fonts/dejavu",
            "/usr/share/fonts/truetype/liberation2"
        ]

        for directory in linux_font_directories:

            if not os.path.isdir(directory):
                continue

            for filename in filenames:

                path = os.path.join(
                    directory,
                    filename
                )

                if os.path.isfile(path):

                    print(
                        "StockTrackerPlugin: Found Linux font: "
                        + path
                    )

                    return path

        # ---------------------------------------------------------
        # 5. Recursive search of common font locations
        # ---------------------------------------------------------

        search_roots = []

        if os.path.isdir(windows_fonts):
            search_roots.append(windows_fonts)

        if os.path.isdir("/usr/share/fonts"):
            search_roots.append("/usr/share/fonts")

        for root_directory in search_roots:

            for root, dirs, files in os.walk(
                root_directory
            ):

                for filename in filenames:

                    if filename in files:

                        path = os.path.join(
                            root,
                            filename
                        )

                        print(
                            "StockTrackerPlugin: Found font: "
                            + path
                        )

                        return path

        # ---------------------------------------------------------
        # Nothing found
        #
        # Return None rather than preventing the plugin from
        # loading.
        # ---------------------------------------------------------

        print(
            "StockTrackerPlugin: WARNING - no TrueType font "
            "found. Using PIL default font."
        )

        return None

    # =============================================================
    # LOAD FONT
    # =============================================================

    def load_font(self, path, size):

        if path is not None:

            try:

                font = ImageFont.truetype(
                    path,
                    size
                )

                print(
                    "StockTrackerPlugin: Loaded font "
                    + os.path.basename(path)
                    + " at "
                    + str(size)
                    + "px"
                )

                return font

            except Exception as error:

                print(
                    "StockTrackerPlugin: Font load error: "
                    + str(error)
                )

        # Last resort only
        return ImageFont.load_default()

    # =============================================================
    # FETCH MARKET DATA
    # =============================================================

    def fetch_intraday_data(
        self,
        ticker_symbol
    ):

        try:

            ticker = yf.Ticker(
                ticker_symbol
            )

            df = ticker.history(
                period="1d",
                interval="5m"
            )

            if df.empty or len(df) < 5:

                df = ticker.history(
                    period="2d",
                    interval="15m"
                )

            prices_series = (
                df["Close"]
                .dropna()
                .tolist()
            )

            if len(prices_series) < 2:

                return {
                    "ok": False
                }

            val_current = float(
                prices_series[-1]
            )

            val_previous = float(
                df["Close"]
                .dropna()
                .iloc[0]
            )

            delta_calculation = (
                (val_current - val_previous)
                / val_previous
            ) * 100.0

            return {
                "prices": prices_series,
                "current": val_current,
                "pct": float(delta_calculation),
                "ok": True
            }

        except Exception as error:

            print(
                "StockTrackerPlugin: "
                + ticker_symbol
                + " error: "
                + str(error)
            )

            return {
                "ok": False
            }

    # =============================================================
    # SPARKLINE
    # =============================================================

    def render_fluid_sparkline(
        self,
        prices,
        is_positive,
        is_metal
    ):

        plt.figure(
            figsize=(2.8, 0.65),
            dpi=100
        )

        if is_positive:

            if is_metal:
                line_color = "#F5B900"
            else:
                line_color = "#00A546"

        else:

            line_color = "#E10F23"

        plt.plot(
            prices,
            color=line_color,
            linewidth=4.0,
            antialiased=True
        )

        plt.axis("off")

        buf = io.BytesIO()

        plt.savefig(
            buf,
            format="png",
            bbox_inches="tight",
            pad_inches=0,
            transparent=True
        )

        buf.seek(0)

        plt.close()

        return Image.open(buf).convert("RGBA")

    # =============================================================
    # IMAGE GENERATION
    # =============================================================

    def generate_image(
        self,
        settings,
        device_config
    ):

        # =========================================================
        # CANVAS
        # =========================================================

        canvas = Image.new(
            "RGB",
            (
                self.width,
                self.height
            ),
            self.COLORS["bg_pure"]
        )

        draw = ImageDraw.Draw(
            canvas
        )

        # =========================================================
        # LARGE FONTS
        # =========================================================

        font_logo = self.load_font(
            self.font_bold_path,
            42
        )

        font_name = self.load_font(
            self.font_bold_path,
            42
        )

        font_price = self.load_font(
            self.font_bold_path,
            38
        )

        font_change = self.load_font(
            self.font_bold_path,
            30
        )

        font_date = self.load_font(
            self.font_regular_path,
            18
        )

        font_offline = self.load_font(
            self.font_bold_path,
            24
        )

        # =========================================================
        # HEADER
        # =========================================================

        date_str = datetime.datetime.now().strftime(
            "%A, %d %B %Y"
        )

        draw.text(
            (40, 12),
            "Market Radar",
            font=font_logo,
            fill=self.COLORS["text_main"]
        )

        # Right aligned date

        date_bbox = draw.textbbox(
            (0, 0),
            date_str,
            font=font_date
        )

        date_width = (
            date_bbox[2]
            - date_bbox[0]
        )

        draw.text(
            (
                self.width
                - 40
                - date_width,
                27
            ),
            date_str,
            font=font_date,
            fill=self.COLORS["text_mute"]
        )

        # Header separator

        draw.line(
            [
                (40, 70),
                (760, 70)
            ],
            fill=self.COLORS["hairline"],
            width=2
        )

        # =========================================================
        # TWO COLUMN / THREE ROW LAYOUT
        # =========================================================

        col_x = [
            40,
            420
        ]

        row_y = [
            82,
            202,
            322
        ]

        # =========================================================
        # MARKET LOOP
        # =========================================================

        for index, item in enumerate(
            self.assets
        ):

            c_idx = index % 2
            r_idx = index // 2

            x = col_x[c_idx]
            y = row_y[r_idx]

            # -----------------------------------------------------
            # Horizontal separator
            # -----------------------------------------------------

            if r_idx > 0 and c_idx == 0:

                draw.line(
                    [
                        (40, y - 10),
                        (760, y - 10)
                    ],
                    fill=self.COLORS["hairline"],
                    width=1
                )

            # -----------------------------------------------------
            # Fetch market data
            # -----------------------------------------------------

            metric = self.fetch_intraday_data(
                item["ticker"]
            )

            if metric["ok"]:

                is_positive = (
                    metric["pct"] >= 0
                )

                is_metal = (
                    item["type"] == "metal"
                )

                # ===============================================
                # MARKET NAME
                # ===============================================

                draw.text(
                    (
                        x,
                        y
                    ),
                    item["name"],
                    font=font_name,
                    fill=self.COLORS["text_main"]
                )

                # ===============================================
                # CURRENT PRICE
                # ===============================================

                value_string = (
                    f"{metric['current']:,.2f}"
                )

                draw.text(
                    (
                        x,
                        y + 47
                    ),
                    value_string,
                    font=font_price,
                    fill=self.COLORS["text_main"]
                )

                # ===============================================
                # PERFORMANCE
                # ===============================================

                sign = (
                    "+"
                    if is_positive
                    else ""
                )

                trend_string = (
                    f"{sign}"
                    f"{metric['pct']:.2f}%"
                )

                if is_metal and is_positive:

                    trend_color = (
                        self.COLORS["yellow"]
                    )

                elif is_positive:

                    trend_color = (
                        self.COLORS["green"]
                    )

                else:

                    trend_color = (
                        self.COLORS["red"]
                    )

                # Percentage

                trend_x = x + 225

                draw.text(
                    (
                        trend_x,
                        y + 2
                    ),
                    trend_string,
                    font=font_change,
                    fill=trend_color
                )

                # ===============================================
                # SPARKLINE
                # ===============================================

                spark = (
                    self.render_fluid_sparkline(
                        metric["prices"],
                        is_positive,
                        is_metal
                    )
                )

                spark.thumbnail(
                    (
                        145,
                        40
                    ),
                    Image.Resampling.LANCZOS
                )

                if spark.mode == "RGBA":

                    mask = spark.getchannel(
                        "A"
                    )

                else:

                    mask = None

                canvas.paste(
                    spark,
                    (
                        trend_x,
                        y + 48
                    ),
                    mask=mask
                )

            else:

                # ===============================================
                # OFFLINE
                # ===============================================

                draw.text(
                    (
                        x,
                        y
                    ),
                    item["name"],
                    font=font_name,
                    fill=self.COLORS["text_main"]
                )

                draw.text(
                    (
                        x,
                        y + 48
                    ),
                    "Offline",
                    font=font_offline,
                    fill=self.COLORS["red"]
                )

        # =========================================================
        # RETURN IMAGE
        # =========================================================

        return canvas
