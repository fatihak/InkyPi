import logging
import os
import io
import json
import base64
import hashlib
import random
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, date

import numpy as np
import pytz
import requests
import icalendar
import recurring_ical_events
from PIL import Image, ImageColor, ImageOps

from plugins.base_plugin.base_plugin import BasePlugin
from plugins.custom_calendar import calendar_renderer
from utils.app_utils import resolve_path

_events_cache = {}  # {url: (fingerprint, events)}
_picture_cache = {}  # {page fingerprint: picture}, most recent last
_sprite_cache = {}  # {filepath: [(col, row), ...]}

logger = logging.getLogger(__name__)

OPEN_METEO_URL = (
    "https://api.open-meteo.com/v1/forecast"
    "?latitude={lat}&longitude={lon}"
    "&current=temperature_2m,apparent_temperature,weather_code,is_day,relative_humidity_2m"
    "&hourly=precipitation_probability"
    "&temperature_unit=fahrenheit&forecast_days=1"
)

WMO_DESCRIPTIONS = {
    0: "Clear sky", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Foggy", 48: "Icy fog",
    51: "Light drizzle", 53: "Drizzle", 55: "Heavy drizzle",
    56: "Light freezing drizzle", 57: "Freezing drizzle",
    61: "Slight rain", 63: "Rain", 65: "Heavy rain",
    66: "Light freezing rain", 67: "Freezing rain",
    71: "Slight snow", 73: "Snow", 75: "Heavy snow", 77: "Snow grains",
    80: "Slight showers", 81: "Showers", 82: "Violent showers",
    85: "Slight snow showers", 86: "Heavy snow showers",
    95: "Thunderstorm", 96: "Thunderstorm w/ hail", 99: "Thunderstorm w/ heavy hail",
}


class CustomCalendar(BasePlugin):

    def generate_settings_template(self):
        template_params = super().generate_settings_template()
        template_params['style_settings'] = True
        return template_params

    def generate_image(self, settings, device_config):
        dimensions = device_config.get_resolution()
        if device_config.get_config("orientation") == "vertical":
            dimensions = dimensions[::-1]

        timezone = device_config.get_config("timezone", default="America/New_York")
        tz = pytz.timezone(timezone)
        now = datetime.now(tz)

        started = time.monotonic()
        urls_and_colors = self.get_calendars(settings)
        # The downloads mostly wait on the network, so run them side by side.
        with ThreadPoolExecutor(max_workers=4) as pool:
            weather_job = pool.submit(self.fetch_weather, settings, now)
            calendar_jobs = [pool.submit(self.download_calendar, url) for url, _ in urls_and_colors]
            weather = weather_job.result()
            calendar_texts = [job.result() for job in calendar_jobs]
        downloaded = time.monotonic()

        time_mode = settings.get("timeMode", "fixed")

        if time_mode == "rolling":
            hours_display = max(4, min(24, int(settings.get("hoursDisplay") or 16)))
            start_hour = max(0, now.hour - hours_display // 2)
            end_hour = start_hour + hours_display
            if end_hour > 24:
                end_hour = 24
                start_hour = max(0, 24 - hours_display)
        else:
            start_hour = max(0, min(23, int(settings.get("startHour") or 6)))
            end_hour = max(start_hour + 1, min(24, int(settings.get("endHour") or 22)))

        days = self.build_days(urls_and_colors, calendar_texts, now, tz, end_hour - start_hour)
        parsed = time.monotonic()

        template_params = {
            "day_name": now.strftime("%A"),
            "full_date": now.strftime("%B %-d, %Y"),
            "weather": weather,
            "days": days,
            "start_hour": start_hour,
            "end_hour": end_hour,
            "total_hours": end_hour - start_hour,
            "now_hour": now.hour,
            "today_iso": now.date().isoformat(),
            "plugin_settings": settings,
        }

        image = self.draw(dimensions, template_params, settings)
        logger.info(
            "Calendar timings: downloads %.1fs, events %.1fs, drawing %.1fs",
            downloaded - started, parsed - downloaded, time.monotonic() - parsed,
        )
        return image

    def draw(self, dimensions, template_params, settings):
        """Draw with Pillow, or with Chromium for the cases that can't handle."""
        if calendar_renderer.supports(settings):
            try:
                has_picture = settings.get("catMode", "sprite") != "none"
                image, box = calendar_renderer.render_page(dimensions, template_params, settings, has_picture)
                picture = self.get_picture(settings, image.tobytes()) if has_picture else None
                if picture:
                    calendar_renderer.draw_picture(image, picture, box)
                return image
            except Exception:
                logger.exception("Direct drawing failed, falling back to Chromium")

        page = json.dumps(template_params, sort_keys=True, default=str).encode()
        template_params["cat_sprite"] = self._to_data_uri(self.get_picture(settings, page))
        image = self.render_image(dimensions, "custom_calendar.html", "custom_calendar.css", template_params)
        if not image:
            raise RuntimeError("Failed to render custom calendar.")
        return image

    def get_picture(self, settings, page):
        """Return the picture to show with this page (its content, as bytes).

        The cats only move when something else on the page changes. Otherwise the
        image comes out identical and InkyPi skips refreshing the screen.
        """
        if settings.get("catMode") == "album":
            return self.get_cat_image(settings)

        choice = f"{settings.get('catMode')}|{settings.get('catColor')}"
        fingerprint = hashlib.sha256(page + choice.encode()).digest()
        picture = _picture_cache.pop(fingerprint, None) or self.get_cat_image(settings)
        _picture_cache[fingerprint] = picture
        while len(_picture_cache) > 4:  # enough for several calendars in a playlist
            del _picture_cache[next(iter(_picture_cache))]
        return picture

    def _to_data_uri(self, image):
        if image is None:
            return None
        buf = io.BytesIO()
        image.save(buf, format="PNG")
        return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()

    def fetch_weather(self, settings, now):
        lat = settings.get("latitude", "").strip()
        lon = settings.get("longitude", "").strip()
        if not lat or not lon:
            return None
        try:
            resp = requests.get(OPEN_METEO_URL.format(lat=lat, lon=lon), timeout=15)
            resp.raise_for_status()
            data = resp.json()
            current = data.get("current", {})
            weather_code = current.get("weather_code", 0)
            is_day = current.get("is_day", 1)
            icon_name = self._weather_code_to_icon(weather_code, is_day)
            icon_path = os.path.join(resolve_path("plugins"), "weather", "icons", f"{icon_name}.png")

            hourly = data.get("hourly", {})
            times = hourly.get("time", [])
            probs = hourly.get("precipitation_probability", [])
            rain_hours = []
            for t, p in zip(times, probs):
                hour = int(t.split("T")[1].split(":")[0])
                if hour >= now.hour and len(rain_hours) < 8:
                    rain_hours.append({"label": self._fmt_hour(hour), "pct": p or 0})

            return {
                "temp_f": round(current.get("temperature_2m", 0)),
                "feels_like_f": round(current.get("apparent_temperature", 0)),
                "humidity": round(current.get("relative_humidity_2m", 0)),
                "condition_text": WMO_DESCRIPTIONS.get(weather_code, ""),
                "icon_path": icon_path,
                "rain_hours": rain_hours,
            }
        except Exception as e:
            logger.error(f"OpenMeteo weather request failed: {e}")
            return None

    def _fmt_hour(self, hour):
        if hour == 0:    return "12am"
        elif hour < 12:  return f"{hour}am"
        elif hour == 12: return "12pm"
        else:            return f"{hour - 12}pm"

    def _weather_code_to_icon(self, code, is_day):
        if code == 0:             icon = "01d"
        elif code == 1:           icon = "022d"
        elif code == 2:           icon = "02d"
        elif code == 3:           icon = "04d"
        elif code in (51,61,80):  icon = "51d"
        elif code in (53,63,81):  icon = "53d"
        elif code in (55,65,82):  icon = "09d"
        elif code == 45:          icon = "50d"
        elif code == 48:          icon = "48d"
        elif code in (56,66):     icon = "56d"
        elif code in (57,67):     icon = "57d"
        elif code in (71,85):     icon = "71d"
        elif code == 73:          icon = "73d"
        elif code in (75,86):     icon = "13d"
        elif code == 77:          icon = "77d"
        elif code in (95,96,99):  icon = "11d"
        else:                     icon = "01d"

        if is_day == 0:
            if icon == "01d":   icon = "01n"
            elif icon == "022d": icon = "022n"
            elif icon == "02d": icon = "02n"
        return icon

    def get_calendars(self, settings):
        """Return the configured calendars as (url, color) pairs."""
        calendar_urls = settings.get("calendarURLs[]") or []
        calendar_colors = settings.get("calendarColors[]") or []
        if isinstance(calendar_urls, str):
            calendar_urls = [calendar_urls]
        if isinstance(calendar_colors, str):
            calendar_colors = [calendar_colors]

        return [
            (url.strip(), color)
            for url, color in zip(calendar_urls, calendar_colors)
            if url.strip()
        ]

    def build_days(self, urls_and_colors, calendar_texts, now, tz, total_hours):
        today = now.date()
        start_dt = tz.localize(datetime(today.year, today.month, today.day))
        end_dt = start_dt + timedelta(days=5)

        all_events = self.parse_all_events(urls_and_colors, calendar_texts, tz, start_dt, end_dt)

        days = []
        for offset in range(5):
            day_date = today + timedelta(days=offset)
            day_start = tz.localize(datetime(day_date.year, day_date.month, day_date.day))
            day_end = day_start + timedelta(days=1)

            all_day_events = []
            timed_events = []

            for ev in all_events:
                if ev["all_day"]:
                    ev_start = date.fromisoformat(ev["start_date"])
                    ev_end = date.fromisoformat(ev["end_date"]) if ev["end_date"] else ev_start + timedelta(days=1)
                    if ev_start <= day_date < ev_end:
                        all_day_events.append(ev)
                else:
                    ev_start_dt = datetime.fromisoformat(ev["start_iso"])
                    ev_end_dt = (
                        datetime.fromisoformat(ev["end_iso"])
                        if ev["end_iso"]
                        else ev_start_dt + timedelta(hours=1)
                    )
                    if ev_start_dt < day_end and ev_end_dt > day_start:
                        clipped_start = max(ev_start_dt, day_start)
                        clipped_end = min(ev_end_dt, day_end)
                        if clipped_end <= clipped_start:
                            continue
                        start_frac = clipped_start.hour + clipped_start.minute / 60.0
                        end_frac = clipped_end.hour + clipped_end.minute / 60.0
                        timed_events.append({
                            **ev,
                            "start_frac": start_frac,
                            "end_frac": end_frac,
                            "start_label": clipped_start.strftime("%-I:%M %p"),
                            "end_label": clipped_end.strftime("%-I:%M %p"),
                        })

            days.append({
                "date_iso": day_date.isoformat(),
                "is_today": day_date == today,
                "header": day_date.strftime("%a %-m/%-d"),
                "all_day_events": all_day_events,
                "timed_events": self.layout_lanes(timed_events, total_hours),
            })

        return days

    # Vertical room a title row needs, as a fraction of the visible day column.
    # Two events may share a lane (the later one drawn over the earlier one's
    # tail) only if their starts are at least this far apart, which keeps the
    # covered event's title row on screen.
    _STACK_GAP_FRAC = 0.055

    def layout_lanes(self, events, total_hours):
        """Lay out overlapping events without hiding any of their titles.

        Events whose starts are far enough apart share a lane and simply overlap,
        with the later one drawn on top — that keeps both at full width and only
        costs the earlier event the tail it was not using for its title. Events
        that start at nearly the same time cannot do that without burying a
        title, so they split the column into side-by-side lanes instead.
        """
        events.sort(key=lambda e: (e["start_frac"], -e["end_frac"]))
        min_gap = self._STACK_GAP_FRAC * total_hours

        cluster, cluster_end = [], None
        for ev in events:
            if cluster and ev["start_frac"] >= cluster_end:
                self._place_cluster(cluster, min_gap)
                cluster, cluster_end = [], None
            cluster.append(ev)
            cluster_end = ev["end_frac"] if cluster_end is None else max(cluster_end, ev["end_frac"])
        if cluster:
            self._place_cluster(cluster, min_gap)

        return events

    def _can_share(self, a, b, min_gap):
        """True if two events can occupy the same horizontal space."""
        # No time overlap at all, so nothing to hide.
        if a["start_frac"] >= b["end_frac"] or b["start_frac"] >= a["end_frac"]:
            return True
        # They overlap, but far enough apart vertically that the one drawn on
        # top starts below the other's title row.
        return abs(a["start_frac"] - b["start_frac"]) >= min_gap

    def _place_cluster(self, cluster, min_gap):
        lanes = []  # lanes[i] holds the events placed in lane i
        for ev in cluster:
            for lane in lanes:
                if all(self._can_share(ev, other, min_gap) for other in lane):
                    lane.append(ev)
                    ev["lane"] = lanes.index(lane)
                    break
            else:
                ev["lane"] = len(lanes)
                lanes.append([ev])

        lane_count = len(lanes)
        lane_width = 100.0 / lane_count
        for ev in cluster:
            # widen rightward across lanes holding nothing this event would bury
            span = 1
            for i in range(ev["lane"] + 1, lane_count):
                if not all(self._can_share(ev, other, min_gap) for other in lanes[i]):
                    break
                span += 1

            width = span * lane_width
            ev["left_pct"] = round(ev["lane"] * lane_width, 2)
            ev["width_pct"] = round(width, 2)
            if width <= 35:
                ev["width_class"] = "cc-tiny"
            elif width <= 60:
                ev["width_class"] = "cc-narrow"
            else:
                ev["width_class"] = ""

            # How much of this event stays uncovered by whatever stacks on top
            # of it. If that band only has room for the title, drop the time row
            # rather than let it render half-buried.
            covering = [
                other["start_frac"]
                for other in lanes[ev["lane"]]
                if other is not ev and ev["start_frac"] < other["start_frac"] < ev["end_frac"]
            ]
            if covering and (min(covering) - ev["start_frac"]) < 2 * min_gap:
                ev["width_class"] = (ev["width_class"] + " cc-clipped").strip()

    def parse_all_events(self, urls_and_colors, calendar_texts, tz, start_dt, end_dt):
        events = []
        for (url, color), text in zip(urls_and_colors, calendar_texts):
            if text is None:
                continue
            try:
                text = self._drop_distant_events(text, start_dt, end_dt)
                # Feeds restamp every event on each download; ignore that when
                # checking whether anything really changed.
                content = self._STAMP_RE.sub("", text) + f"{start_dt}{end_dt}{color}"
                fingerprint = hashlib.sha256(content.encode()).digest()
                cached = _events_cache.get(url)
                if not cached or cached[0] != fingerprint:
                    cached = (fingerprint, self._parse_calendar(text, tz, color, start_dt, end_dt))
                    _events_cache[url] = cached
                events.extend(cached[1])
            except Exception as e:
                logger.error(f"Failed to parse calendar {url}: {e}")
        return events

    def _parse_calendar(self, text, tz, color, start_dt, end_dt):
        cal = icalendar.Calendar.from_ical(text)
        text_color = self.get_contrast_color(color)
        parsed = (
            self.parse_event(ev, tz, color, text_color)
            for ev in recurring_ical_events.of(cal).between(start_dt, end_dt)
        )
        return [ev for ev in parsed if ev]

    def parse_event(self, event, tz, color, text_color):
        try:
            title = str(event.get("summary", "Untitled"))
            dtstart = event.decoded("dtstart")
            if isinstance(dtstart, datetime):
                dtstart_aware = dtstart.astimezone(tz)
                end_iso = None
                if "dtend" in event:
                    end_iso = event.decoded("dtend").astimezone(tz).isoformat()
                elif "duration" in event:
                    end_iso = (dtstart + event.decoded("duration")).astimezone(tz).isoformat()
                return {
                    "title": title,
                    "all_day": False,
                    "start_iso": dtstart_aware.isoformat(),
                    "end_iso": end_iso,
                    "start_date": None,
                    "end_date": None,
                    "color": color,
                    "text_color": text_color,
                }
            else:
                end_date = None
                if "dtend" in event:
                    dtend = event.decoded("dtend")
                    end_date = dtend.isoformat() if hasattr(dtend, "isoformat") else str(dtend)
                return {
                    "title": title,
                    "all_day": True,
                    "start_iso": None,
                    "end_iso": None,
                    "start_date": dtstart.isoformat(),
                    "end_date": end_date,
                    "color": color,
                    "text_color": text_color,
                }
        except Exception as e:
            logger.warning(f"Failed to parse event: {e}")
            return None

    def download_calendar(self, url):
        """Return the calendar's ICS text, or None if it can't be downloaded."""
        if url.startswith("webcal://"):
            url = url.replace("webcal://", "https://")
        try:
            response = requests.get(url, timeout=30)
            response.raise_for_status()
            return response.text
        except Exception as e:
            logger.error(f"Failed to fetch calendar {url}: {e}")
            return None

    _EVENT_RE = re.compile(r"^BEGIN:VEVENT\r?\n.*?^END:VEVENT[ \t]*(?:\r?\n|\Z)", re.S | re.M)
    _UNUSUAL_RE = re.compile(r"^(?:RDATE|DURATION)[;:]|RANGE=", re.M)
    _RULE_RE = re.compile(r"^RRULE[;:]", re.M)
    _UNTIL_RE = re.compile(r"^RRULE[;:][^\r\n]*UNTIL=(\d{8})", re.M)
    _MOVED_RE = re.compile(r"^RECURRENCE-ID", re.M)
    _MOVED_FROM_RE = re.compile(r"^RECURRENCE-ID[^:\r\n]*:(\d{8})", re.M)
    _STAMP_RE = re.compile(r"^DTSTAMP[^\r\n]*\r?\n", re.M)
    _START_RE = re.compile(r"^DTSTART[^:\r\n]*:(\d{8})", re.M)
    _END_RE = re.compile(r"^DTEND[^:\r\n]*:(\d{8})", re.M)

    def _drop_distant_events(self, text, start_dt, end_dt):
        """Cut events nowhere near the visible days out of the ICS text.

        Calendar feeds carry years of history, and parsing it is slow on a Pi.
        Anything unusual is kept for the real parser to judge.
        """
        # two spare days on each side cover any timezone difference
        first = (start_dt - timedelta(days=2)).strftime("%Y%m%d")
        long_ago = (start_dt - timedelta(days=60)).strftime("%Y%m%d")
        last = (end_dt + timedelta(days=2)).strftime("%Y%m%d")

        def keep_or_drop(match):
            event = match.group(0)
            start = self._START_RE.search(event)
            if not start or self._UNUSUAL_RE.search(event):
                return event
            if start.group(1) > last and not self._MOVED_RE.search(event):
                return ""
            end = (self._END_RE.search(event) or start).group(1)
            if self._RULE_RE.search(event):
                # A series that has finished. Allow for its last event being long.
                until = self._UNTIL_RE.search(event)
                return "" if until and until.group(1) < long_ago and end < long_ago else event
            if self._MOVED_RE.search(event):
                # One changed event of a series. It also cancels the original
                # date, so both dates must be out of view.
                moved_from = self._MOVED_FROM_RE.search(event)
                if not moved_from:
                    return event
                away = start.group(1) > last or end < first
                return "" if away and not long_ago <= moved_from.group(1) <= last else event
            return "" if end < first else event

        return self._EVENT_RE.sub(keep_or_drop, text)

    # (x, y, type) — type is "furniture" or "floor"
    _POSITIONS = [
        (250, 215, "furniture"),  # in the bed
        (75,  215, "furniture"),  # on top of shelf
        (410, 225, "furniture"),  # on top of cat tree
        (210, 260, "floor"),
        (270, 275, "floor"),
        (195, 310, "floor"),
        (250, 328, "floor"),
        (315, 300, "floor"),
        (150, 345, "floor"),
        (345, 352, "floor"),
    ]

    _SLEEP_ROWS = {2, 6}
    _BOX_ROWS   = {9, 10, 11}
    _ANY_ROWS   = {0, 1, 3, 4, 5, 7, 8, 12, 14, 15, 16, 17}

    def _catalog_sprites(self, sheet_path):
        if sheet_path not in _sprite_cache:
            sheet = Image.open(sheet_path).convert("RGBA")
            cols = sheet.width // 32
            rows = sheet.height // 32
            pixels = np.asarray(sheet)
            drawn = (pixels[..., 3] > 30) & (pixels[..., :3] < 230).any(axis=2)
            valid_by_row = {}
            for row in range(rows):
                for col in range(cols):
                    tile = drawn[row*32:row*32+32, col*32:col*32+32]
                    if tile.sum() > 30:
                        valid_by_row.setdefault(row, []).append(col)
            _sprite_cache[sheet_path] = (sheet, valid_by_row)
        return _sprite_cache[sheet_path]

    def _pick_sprite(self, sheet_path, state_path, pos_type, allow_box=True):
        sheet, valid_by_row = self._catalog_sprites(sheet_path)

        if pos_type == "furniture":
            allowed = self._SLEEP_ROWS | self._ANY_ROWS
        elif allow_box:
            allowed = self._BOX_ROWS | self._ANY_ROWS
        else:
            allowed = self._ANY_ROWS

        valid_rows = [r for r in valid_by_row if r in allowed]
        if not valid_rows:
            valid_rows = list(valid_by_row.keys())

        last_row = None
        if os.path.exists(state_path):
            try:
                with open(state_path) as f:
                    last_row = json.load(f).get("row")
            except Exception:
                pass

        candidates = [r for r in valid_rows if r != last_row] or valid_rows
        chosen_row = random.choice(candidates)
        chosen_col = random.choice(valid_by_row[chosen_row])

        with open(state_path, "w") as f:
            json.dump({"row": chosen_row}, f)

        sprite = sheet.crop((chosen_col*32, chosen_row*32, chosen_col*32+32, chosen_row*32+32))
        if random.random() < 0.5:
            sprite = ImageOps.mirror(sprite)
        return sprite

    def _remove_background(self, img, tolerance=40):
        pixels = np.array(img)
        distance = np.abs(pixels[..., :3].astype(int) - pixels[0, 0, :3])
        pixels[(distance <= tolerance).all(axis=2), 3] = 0
        return Image.fromarray(pixels)

    _IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp"}

    def _get_album_image(self, folder):
        images = sorted(
            f for f in os.listdir(folder)
            if os.path.splitext(f)[1].lower() in self._IMAGE_EXTS
        )
        if not images:
            return None
        state_path = os.path.join(folder, ".album_state.json")
        index = 0
        if os.path.exists(state_path):
            try:
                with open(state_path) as f:
                    index = json.load(f).get("index", 0)
            except Exception:
                pass
        index = index % len(images)
        with open(state_path, "w") as f:
            json.dump({"index": (index + 1) % len(images)}, f)
        with Image.open(os.path.join(folder, images[index])) as img:
            # the panel is far smaller than a photo, so don't hold on to full size
            img.thumbnail((1600, 1600))
            return img.convert("RGBA")

    def get_cat_image(self, settings):
        asset_dir = os.path.join(os.path.dirname(__file__), "assets")
        cat_mode  = settings.get("catMode", "sprite")
        room_path = os.path.join(asset_dir, "cat_room.png")

        try:
            if cat_mode == "album":
                folder = settings.get("albumPath", "").strip()
                if not folder or not os.path.isdir(folder):
                    return None
                return self._get_album_image(folder)
            elif cat_mode == "room" and os.path.exists(room_path):
                room = Image.open(room_path).convert("RGBA")
                room = self._remove_background(room)
                cat_size = 48
                positions = random.sample(self._POSITIONS, min(3, len(self._POSITIONS)))
                box_used = False
                for (x, y, pos_type), color in zip(positions, ["white", "grey", "orange"]):
                    sheet_path = os.path.join(asset_dir, f"cat_{color}.png")
                    state_path = os.path.join(asset_dir, f"cat_state_{color}.json")
                    if not os.path.exists(sheet_path):
                        continue
                    sprite = self._pick_sprite(sheet_path, state_path, pos_type, allow_box=not box_used)
                    with open(state_path) as f:
                        chosen_row = json.load(f).get("row")
                    if chosen_row in self._BOX_ROWS:
                        box_used = True
                    sprite_scaled = sprite.resize((cat_size, cat_size), Image.NEAREST)
                    room.paste(sprite_scaled, (x - cat_size // 2, y - cat_size), sprite_scaled)
                render_w = 650
                render_h = int(room.height * render_w / room.width)
                return room.resize((render_w, render_h), Image.LANCZOS)
            else:
                color = settings.get("catColor", "none")
                if color == "none":
                    return None
                sheet_path = os.path.join(asset_dir, f"cat_{color}.png")
                state_path = os.path.join(asset_dir, f"cat_state_{color}.json")
                if not os.path.exists(sheet_path):
                    return None
                sprite = self._pick_sprite(sheet_path, state_path, "floor")
                return sprite.resize((64, 64), Image.NEAREST)
        except Exception as e:
            logger.warning(f"Failed to load cat sprite: {e}")
            return None

    def get_contrast_color(self, color):
        r, g, b = ImageColor.getrgb(color)
        yiq = (r * 299 + g * 587 + b * 114) / 1000
        return "#000000" if yiq >= 150 else "#ffffff"
