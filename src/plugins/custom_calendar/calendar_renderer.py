"""Draws the custom calendar directly with Pillow.

Launching Chromium to screenshot an HTML page dominates refresh time on a small
Pi. This module reproduces render/custom_calendar.html + custom_calendar.css
without a browser. The numbers here mirror that stylesheet, so change both
together: the HTML version is still used as a fallback, and for the style
options listed in `supports()`.
"""
import logging
import os
import re

from PIL import Image, ImageColor, ImageDraw, ImageFont

from utils.app_utils import get_font

logger = logging.getLogger(__name__)

GRID = (0x99, 0x99, 0x99)
PANEL_BORDER = (0xBB, 0xBB, 0xBB)
# The panel's own red and yellow, so they print solid instead of dithered
NOW_RED = (205, 36, 37)
NOW_YELLOW = (231, 222, 35)
TODAY_BLUE = (37, 99, 235)

GUTTER_W = 52

# Jost's ascent / descent, as a fraction of the font size
ASCENT, DESCENT = 1.070, 0.375

# width class -> (font scale, vertical padding, horizontal padding, line height)
EVENT_STYLES = {
    "": (0.95, 3, 6, 1.3),
    "cc-narrow": (0.82, 2, 3, 1.15),
    "cc-tiny": (0.72, 1, 2, 1.1),
}

# Used for characters Jost has no glyph for
FALLBACK_FONTS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
]
# (path, the only bitmap size the font ships)
EMOJI_FONTS = [
    ("/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf", 109),
    ("/System/Library/Fonts/Apple Color Emoji.ttc", 160),
]
# Invisible characters that only modify the emoji before them
EMOJI_MODIFIERS = {"\u200d", "\ufe0e", "\ufe0f"}

_font_cache = {}
_glyph_cache = {}


def supports(settings):
    """Frames and background images are rare enough to leave to the HTML version."""
    return (
        settings.get("selectedFrame") in (None, "", "None")
        and settings.get("backgroundOption") != "image"
    )


# ── Text ─────────────────────────────────────────────────────────────────────

def _load_font(path, size):
    key = (path, size)
    if key not in _font_cache:
        try:
            _font_cache[key] = ImageFont.truetype(path, size) if os.path.exists(path) else None
        except OSError as e:
            logger.warning(f"Could not load font {path}: {e}")
            _font_cache[key] = None
    return _font_cache[key]


def _has_glyph(font_key, font, char):
    """True if the font can draw char, judged by comparing with its missing-glyph box."""
    key = (font_key, char)
    if key not in _glyph_cache:
        missing, glyph = font.getmask("\uffff"), font.getmask(char)
        _glyph_cache[key] = char.isspace() or (
            glyph.size != missing.size or bytes(glyph) != bytes(missing)
        )
    return _glyph_cache[key]


class TextStyle:
    """A Jost size and weight, able to measure, wrap and draw text."""

    def __init__(self, size, bold=False, line_height=None):
        self.size = size
        self.weight = "bold" if bold else "normal"
        key = ("Jost", self.weight, size)
        if key not in _font_cache:
            _font_cache[key] = get_font("Jost", size, self.weight)
        self.font = _font_cache[key]

        ascent, descent = round(size * ASCENT), round(size * DESCENT)
        self.line_height = size * line_height if line_height else ascent + descent
        self.baseline = (self.line_height - ascent - descent) / 2 + ascent

    def _runs(self, text):
        """Split text into (kind, font, text) runs, dropping anything undrawable."""
        # Probe at a fixed size so results are shared between text styles.
        probe_key = ("Jost-probe", self.weight)
        if probe_key not in _font_cache:
            _font_cache[probe_key] = get_font("Jost", 32, self.weight)
        probe = _font_cache[probe_key]

        runs = []
        for char in text:
            if char in EMOJI_MODIFIERS or 0x1F3FB <= ord(char) <= 0x1F3FF:
                if runs and runs[-1][0] == "emoji":
                    runs[-1][2] += char
                continue
            if _has_glyph(self.weight, probe, char):
                kind, font = "text", self.font
            else:
                kind, font = self._fallback(char)
                if font is None:
                    continue
            if runs and runs[-1][1] is font:
                runs[-1][2] += char
            else:
                runs.append([kind, font, char])
        return runs

    def _fallback(self, char):
        if ord(char) < 0x1F000:
            for path in FALLBACK_FONTS:
                probe = _load_font(path, 32)
                if probe and _has_glyph(path, probe, char):
                    return "text", _load_font(path, self.size)
        for path, size in EMOJI_FONTS:
            font = _load_font(path, size)
            if font and font.getlength(char) > 0:
                return "emoji", font
        return None, None

    def _run_width(self, kind, font, text):
        width = font.getlength(text)
        return width * self.size / font.size if kind == "emoji" else width

    def width(self, text):
        return sum(self._run_width(*run) for run in self._runs(text))

    def draw(self, image, x, y, text, color, opacity=1.0):
        """Draw one line whose line box starts at (x, y). Returns the end x."""
        baseline = round(y + self.baseline)
        for kind, font, chunk in self._runs(text):
            width = self._run_width(kind, font, chunk)
            if kind == "emoji":
                self._draw_emoji(image, x, baseline, font, chunk, width)
            else:
                self._draw_run(image, x, baseline, font, chunk, color, opacity)
            x += width
        return x

    @staticmethod
    def _draw_run(image, x, baseline, font, text, color, opacity):
        # Drawn through a mask because Pillow ignores alpha in a text colour.
        x0, y0, x1, y1 = font.getbbox(text, anchor="ls")
        origin = (int(x + x0) - 1, int(baseline + y0) - 1)
        size = (int(x1 - x0) + 4, int(y1 - y0) + 4)
        mask = Image.new("L", size, 0)
        ImageDraw.Draw(mask).text(
            (x - origin[0], baseline - origin[1]), text,
            font=font, fill=round(255 * opacity), anchor="ls",
        )
        image.paste(color, (*origin, origin[0] + size[0], origin[1] + size[1]), mask)

    def _draw_emoji(self, image, x, baseline, font, text, width):
        try:
            box = font.getbbox(text)
            tile = Image.new("RGBA", (max(1, int(box[2])), max(1, int(box[3]))), (0, 0, 0, 0))
            ImageDraw.Draw(tile).text((0, 0), text, font=font, embedded_color=True)
            tile = tile.crop((0, int(box[1]), tile.width, tile.height))
            height = max(1, round(tile.height * width / tile.width))
            tile = tile.resize((max(1, round(width)), height), Image.LANCZOS)
            top = round(baseline + self.size * 0.2 - height)
            image.paste(tile, (round(x), top), tile)
        except (OSError, ValueError) as e:
            logger.warning(f"Could not draw emoji: {e}")

    def wrap(self, text, max_width):
        """Break text into lines, splitting words only when they can't fit alone."""
        lines, line = [], ""
        # a hyphen is a break opportunity, but stays on the line it ends
        for word in re.findall(r"\s+|[^\s-]*-+|[^\s-]+", text.strip()):
            if word.isspace():
                if line:
                    line += " "
                continue
            if self.width(line + word) <= max_width:
                line += word
                continue
            if line.strip():
                lines.append(line.rstrip())
            line = word
            while len(line) > 1 and self.width(line) > max_width:
                cut = len(line) - 1
                while cut > 1 and self.width(line[:cut]) > max_width:
                    cut -= 1
                lines.append(line[:cut])
                line = line[cut:]
        if line.strip():
            lines.append(line.rstrip())
        return lines

    def ellipsize(self, text, max_width):
        text = " ".join(text.split())
        if self.width(text) <= max_width:
            return text
        while text and self.width(text + "…") > max_width:
            text = text[:-1]
        return text + "…"


# ── Shapes ───────────────────────────────────────────────────────────────────

def _fill(image, x0, y0, x1, y1, color, opacity=1.0):
    """Fill the pixels between two edges, given as fractional coordinates."""
    x0, y0, x1, y1 = round(x0), round(y0), round(x1), round(y1)
    if x1 > x0 and y1 > y0:
        ImageDraw.Draw(image, "RGBA").rectangle(
            (x0, y0, x1 - 1, y1 - 1), fill=(*color, round(255 * opacity))
        )


def _rounded_mask(size, radius):
    scale = 4
    mask = Image.new("L", (size[0] * scale, size[1] * scale), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, mask.width - 1, mask.height - 1), radius * scale, fill=255
    )
    return mask.resize(size, Image.BOX)


def _paste_box(image, box, color, radius, draw_content, border=False):
    """Draw a rounded box whose content is clipped to it.

    draw_content(tile, dx, dy) gets the offsets to subtract from page coordinates.
    """
    x0, y0, x1, y1 = (round(v) for v in box)
    size = (max(1, x1 - x0), max(1, y1 - y0))
    tile = Image.new("RGB", size, color)
    draw_content(tile, x0, y0)
    mask = _rounded_mask(size, radius)
    if border:
        inner = Image.new("L", size, 0)
        if size[0] > 2 and size[1] > 2:
            inner.paste(_rounded_mask((size[0] - 2, size[1] - 2), radius - 1), (1, 1))
        edge = Image.new("RGB", size, tuple(round(c * 0.65) for c in color))
        tile = Image.composite(tile, edge, inner)
    image.paste(tile, (x0, y0), mask)


# ── Page ─────────────────────────────────────────────────────────────────────

def _margin(settings, side):
    value = settings.get(f"{side}Margin") or settings.get("margin") or 5
    try:
        return float(value)
    except (TypeError, ValueError):
        return 5.0


def render_page(dimensions, data, settings, has_picture=False):
    """Draw everything except the picture in the bottom left.

    `data` holds the same values the HTML template receives. Returns the RGB
    image and the box to pass to draw_picture (None without a picture).
    """
    width, height = dimensions
    vw = width / 100

    background = (255, 255, 255)
    if settings.get("backgroundOption") == "color" and settings.get("backgroundColor"):
        background = ImageColor.getrgb(settings["backgroundColor"])[:3]
    text_color = ImageColor.getrgb(settings.get("textColor") or "#000000")[:3]

    image = Image.new("RGB", (width, height), background)

    padding = 1.5 * vw
    left = _margin(settings, "left") + padding
    top = _margin(settings, "top") + padding
    right = width - _margin(settings, "right") - padding
    # The page is 100% tall plus its top margin, so the bottom margin has no effect.
    bottom = min(height, height + _margin(settings, "top") - padding)

    split = left + 0.42 * (right - left)
    picture_box = _draw_left(image, data, has_picture, (left, top, split, bottom), vw, text_color)
    _draw_grid(image, data, (split + 10, top, right, bottom), vw, text_color)
    return image, picture_box


def _draw_left(image, data, has_picture, box, vw, color):
    left, top, split, bottom = box
    _fill(image, split - 1, top, split, bottom, PANEL_BORDER)

    em = 1.6 * vw
    right = split - 1 - 18
    y = top + 8 + 4

    style = TextStyle(3.2 * em, bold=True, line_height=1.0)
    style.draw(image, left, y, data["day_name"], color)
    y += style.line_height + 2

    style = TextStyle(1.25 * em)
    style.draw(image, left, y, data["full_date"], color, 0.8)
    y += style.line_height

    if data.get("weather"):
        y = _draw_weather(image, data["weather"], left, right, y + 18, vw, em, color)

    if not has_picture:
        return None
    y += 6
    _fill(image, left, y, right, y + 1, GRID)
    return left, y + 1 + 6 + 6, right, bottom - 8


def _draw_weather(image, weather, left, right, y, vw, em, color):
    temp = TextStyle(14 * vw, bold=True, line_height=1.0)
    x = temp.draw(image, left, y, str(weather["temp_f"]), color)
    unit = TextStyle(14 * vw * 0.3)
    # share the big number's baseline
    x = unit.draw(image, x, y + temp.baseline - unit.baseline, "°F", color)

    if weather.get("icon_path") and os.path.exists(weather["icon_path"]):
        size = round(11 * vw)
        with Image.open(weather["icon_path"]) as source:
            icon = source.convert("RGBA").resize((size, size), Image.LANCZOS)
        image.paste(icon, (round(x + 8), round(y + (temp.line_height - size) / 2)), icon)
    y += temp.line_height + 6

    style = TextStyle(1.1 * em)
    style.draw(image, left, y, weather["condition_text"], color)
    # an empty description takes up no line
    y += (style.line_height if weather["condition_text"] else 0) + 4

    style = TextStyle(0.95 * em)
    summary = f"Feels like {weather['feels_like_f']}°  ·  Humidity {weather['humidity']}%"
    style.draw(image, left, y, summary, color, 0.7)
    y += style.line_height

    if weather.get("rain_hours"):
        y += 6
        label = TextStyle(0.82 * em, bold=True)
        value = TextStyle(0.82 * em)
        space = value.width(" ")
        x = left
        for hour in weather["rain_hours"]:
            percent = f"{hour['pct']}%"
            chip = label.width(hour["label"]) + space + value.width(percent)
            if x > left and x + chip > right:
                x = left
                y += value.line_height + 4
            end = label.draw(image, x, y, hour["label"], color)
            value.draw(image, end + space, y, percent, color, 0.8)
            x += chip + 10
        y += value.line_height
    return y


def draw_picture(image, source, box):
    """Fit the picture to the box, aligned to its bottom left corner."""
    left, top, right, bottom = box
    scale = min((right - left) / source.width, (bottom - top) / source.height)
    size = (round(source.width * scale), round(source.height * scale))
    if size[0] < 1 or size[1] < 1:
        return
    # keep enlarged pixel art crisp
    picture = source.resize(size, Image.NEAREST if scale > 1 else Image.LANCZOS)
    mask = picture if picture.mode == "RGBA" else None
    image.paste(picture, (round(left), round(bottom) - size[1]), mask)


def _hour_label(hour):
    if hour % 24 == 0:
        return "12am"
    if hour < 12:
        return f"{hour}am"
    return "12pm" if hour == 12 else f"{hour - 12}pm"


def _draw_grid(image, data, box, vw, color):
    left, top, right, bottom = box
    em = 1.35 * vw
    days = data["days"]
    col_w = (right - left - GUTTER_W) / len(days)
    columns = [left + GUTTER_W + i * col_w for i in range(len(days))]

    header = TextStyle(em, bold=True)
    small = TextStyle(0.85 * em)
    chip = TextStyle(0.90 * em)

    header_bottom = top + 4 + header.line_height + 6 + 1
    most_all_day = max(len(day["all_day_events"]) for day in days)
    chip_h = chip.line_height + 4
    all_day_h = max(20, small.line_height + 1, 2 + most_all_day * (chip_h + 1) + 2 + 1)
    grid_top = header_bottom + all_day_h

    # Row 1: headers
    _fill(image, left, header_bottom - 1, left + GUTTER_W, header_bottom, GRID)
    for x, day in zip(columns, days):
        if day["is_today"]:
            _fill(image, x, top, x + col_w, header_bottom, TODAY_BLUE, 0.12)
        _fill(image, x, header_bottom - 1, x + col_w, header_bottom, GRID)
        _fill(image, x, top, x + 1, header_bottom, GRID)
        text_x = x + 1 + (col_w - 1 - header.width(day["header"])) / 2
        header.draw(image, text_x, top + 4, day["header"], color)

    # Row 2: all-day events
    _fill(image, left, grid_top - 1, left + GUTTER_W, grid_top, GRID, 0.7)
    label_x = left + GUTTER_W - 4 - small.width("all-day")
    small.draw(
        image, label_x, header_bottom + (all_day_h - 1 - small.line_height) / 2, "all-day", color, 0.7
    )
    for x, day in zip(columns, days):
        if day["is_today"]:
            _fill(image, x, header_bottom, x + col_w, grid_top, TODAY_BLUE, 0.05)
        _fill(image, x, grid_top - 1, x + col_w, grid_top, GRID)
        _fill(image, x, header_bottom, x + 1, grid_top, GRID)
        y = header_bottom + 2
        for event in day["all_day_events"]:
            _draw_all_day(image, event, (x + 4, y, x + col_w - 3, y + chip_h), chip)
            y += chip_h + 1

    # Row 3: hours
    total = data["total_hours"]
    row_h = (bottom - grid_top) / total
    hour_style = TextStyle(0.85 * em, line_height=1.0)
    for i in range(total):
        hour = data["start_hour"] + i
        y = grid_top + i * row_h
        if hour == data["now_hour"]:
            _draw_now_label(image, left, y, _hour_label(hour), 0.85 * em)
        else:
            hour_style.draw(image, left, y + 1, _hour_label(hour), color, 0.75)

    for x, day in zip(columns, days):
        if day["is_today"]:
            _fill(image, x, grid_top, x + col_w, bottom, TODAY_BLUE, 0.05)
            row = data["now_hour"] - data["start_hour"]
            if 0 <= row < total:
                y = grid_top + row * row_h
                _fill(image, x + 1, y, x + col_w, y + row_h, NOW_YELLOW)
        for i in range(1, total + 1):
            line = round(grid_top + i * row_h)
            _fill(image, x + 1, line - 1, x + col_w, line, GRID)
        _fill(image, x, grid_top, x + 1, bottom, GRID)

    column_h = bottom - grid_top
    for x, day in zip(columns, days):
        for event in day["timed_events"]:
            _draw_timed(image, event, data, (x + 1, grid_top, col_w - 1, column_h), em)


def _draw_now_label(image, left, y, label, size):
    """The current hour's label, as white text on a red pill."""
    style = TextStyle(size, bold=True, line_height=1.0)
    box = (left - 4, y, left + style.width(label) + 4, y + size + 8)
    _paste_box(image, box, NOW_RED, 4, lambda tile, dx, dy: style.draw(
        tile, left - dx, y + 4 - dy, label, (255, 255, 255)
    ))


def _draw_all_day(image, event, box, style):
    x0, y0, x1, _ = box
    color = ImageColor.getrgb(event["color"])[:3]
    text_color = ImageColor.getrgb(event["text_color"])[:3]

    def content(tile, dx, dy):
        title = style.ellipsize(event["title"], x1 - x0 - 10)
        style.draw(tile, x0 + 5 - dx, y0 + 2 - dy, title, text_color)

    _paste_box(image, box, color, 3, content)


def _draw_timed(image, event, data, column, em):
    col_x, col_y, col_w, col_h = column
    total = data["total_hours"]
    top = (event["start_frac"] - data["start_hour"]) / total
    end = (event["end_frac"] - data["start_hour"]) / total
    if end <= 0 or top >= 1:
        return
    top = max(top, 0)
    height = max(min(end, 1) - top, 0.015)

    x0 = col_x + event["left_pct"] / 100 * col_w + 2
    x1 = x0 + event["width_pct"] / 100 * col_w - 4
    y0 = col_y + top * col_h
    y1 = y0 + height * col_h

    classes = event["width_class"].split()
    size_class = next((c for c in classes if c in EVENT_STYLES), "")
    scale, pad_y, pad_x, line_height = EVENT_STYLES[size_class]
    show_time = not classes

    color = ImageColor.getrgb(event["color"])[:3]
    text_color = ImageColor.getrgb(event["text_color"])[:3]
    title_style = TextStyle(scale * em, bold=True, line_height=line_height)

    def content(tile, dx, dy):
        x, y = x0 + 1 + pad_x, y0 + 1 + pad_y
        for line in title_style.wrap(event["title"], x1 - x0 - 2 * (1 + pad_x)):
            if y - dy >= tile.height:
                return
            title_style.draw(tile, x - dx, y - dy, line, text_color)
            y += title_style.line_height
        if show_time:
            time_style = TextStyle(scale * em * 0.88, line_height=line_height)
            time_style.draw(tile, x - dx, y + 2 - dy, event["start_label"], text_color, 0.88)

    _paste_box(image, (x0, y0, x1, y1), color, 4, content, border=True)
