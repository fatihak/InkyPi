from plugins.base_plugin.base_plugin import BasePlugin
import logging
import os
from datetime import datetime
import pytz
import requests

logger = logging.getLogger(__name__)

UNITS = {
    "standard": {"temperature": "K", "show_degree": False},
    "metric": {"temperature": "°C", "show_degree": True},
    "imperial": {"temperature": "°F", "show_degree": True},
}

OWM_WEATHER_URL = (
    "https://api.openweathermap.org/data/3.0/onecall"
    "?lat={lat}&lon={long}&units={units}&exclude=minutely&appid={api_key}"
)
OWM_GEOCODING_URL = (
    "https://api.openweathermap.org/geo/1.0/reverse"
    "?lat={lat}&lon={long}&limit=1&appid={api_key}"
)

OPEN_METEO_FORECAST_URL = (
    "https://api.open-meteo.com/v1/forecast"
    "?latitude={lat}&longitude={long}"
    "&current=temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,is_day"
    "&hourly=temperature_2m,precipitation_probability,weather_code,is_day,uv_index"
    "&daily=weather_code,temperature_2m_max,temperature_2m_min,uv_index_max,precipitation_probability_max"
    "&timezone=auto&models=best_match&forecast_days=8"
)

OPEN_METEO_UNIT_PARAMS = {
    "standard": "temperature_unit=celsius&wind_speed_unit=ms&precipitation_unit=mm",
    "metric": "temperature_unit=celsius&wind_speed_unit=kmh&precipitation_unit=mm",
    "imperial": "temperature_unit=fahrenheit&wind_speed_unit=mph&precipitation_unit=inch",
}

VALID_OWM_ICONS = {
    "01d", "01n", "02d", "02n", "03d", "04d", "09d", "10d", "10n", "11d", "13d", "50d",
}

COOL_STOPS = [
    (0.0, (43, 94, 168)),    # #2B5EA8 deep cool blue
    (0.5, (74, 146, 223)),   # #4A92DF medium royal blue
    (1.0, (122, 197, 239)),  # #7AC5EF light sky blue
]

WARM_STOPS = [
    (0.0, (242, 202, 100)),  # #F2CA64 warm soft gold
    (0.5, (240, 155, 68)),   # #F09B44 warm amber-orange
    (1.0, (232, 93, 74)),    # #E85D4A warm coral-red
]


def _sample_stops(stops, u):
    clamped = max(0.0, min(1.0, u))
    for i in range(len(stops) - 1):
        t0, c0 = stops[i]
        t1, c1 = stops[i + 1]
        if t0 <= clamped <= t1:
            local_t = (clamped - t0) / max(0.0001, t1 - t0)
            r = round(c0[0] + (c1[0] - c0[0]) * local_t)
            g = round(c0[1] + (c1[1] - c0[1]) * local_t)
            b = round(c0[2] + (c1[2] - c0[2]) * local_t)
            return f"rgb({r},{g},{b})"
    last = stops[-1][1]
    return f"rgb({last[0]},{last[1]},{last[2]})"


def interpolate_temp_color(ratio):
    """Map normalized temperature ratio [0..1] smoothly from cool blue to warm coral-red."""
    clamped = max(0.0, min(1.0, ratio))
    if clamped < 0.5:
        return _sample_stops(COOL_STOPS, clamped / 0.499)
    return _sample_stops(WARM_STOPS, (clamped - 0.5) / 0.5)


def wmo_to_icon(code, is_day=1):
    suffix = "d" if is_day else "n"
    if code == 0:
        return f"01{suffix}.png"
    if code == 1:
        return f"022{suffix}.png"
    if code == 2:
        return f"02{suffix}.png"
    if code == 3:
        return "04d.png"
    if code in (45, 48):
        return "48d.png"
    if code == 51:
        return "51d.png"
    if code in (53, 55):
        return "53d.png"
    if code == 56:
        return "56d.png"
    if code == 57:
        return "57d.png"
    if code in (61, 63, 65):
        return f"10{suffix}.png"
    if code in (66, 67, 80, 81, 82):
        return "09d.png"
    if code == 71:
        return "71d.png"
    if code == 73:
        return "73d.png"
    if code == 77:
        return "77d.png"
    if code in (75, 85, 86):
        return "13d.png"
    if code in (95, 96, 99):
        return "11d.png"
    return "02d.png"


def wmo_to_condition_label(code):
    mapping = {
        0: "Clear Sky",
        1: "Mainly Clear",
        2: "Partly Cloudy",
        3: "Overcast",
        45: "Fog",
        48: "Fog",
        51: "Light Drizzle",
        53: "Drizzle",
        55: "Drizzle",
        56: "Freezing Drizzle",
        57: "Freezing Drizzle",
        61: "Light Rain",
        63: "Rain",
        65: "Heavy Rain",
        66: "Freezing Rain",
        67: "Freezing Rain",
        71: "Light Snow",
        73: "Snow",
        75: "Heavy Snow",
        77: "Snow Grains",
        80: "Rain Showers",
        81: "Rain Showers",
        82: "Rain Showers",
        85: "Snow Showers",
        86: "Snow Showers",
        95: "Thunderstorm",
        96: "Severe Storm",
        99: "Severe Storm",
    }
    return mapping.get(code, "Partly Cloudy")


def owm_icon_to_local(icon_code):
    if icon_code in VALID_OWM_ICONS:
        return f"{icon_code}.png"
    day_code = icon_code[:-1] + "d" if icon_code.endswith("n") else icon_code
    if day_code in VALID_OWM_ICONS:
        return f"{day_code}.png"
    return "02d.png"


def format_hour_ampm(hour24, time_format):
    if time_format == "24h":
        return f"{hour24:02d}:00"
    h12 = hour24 % 12 or 12
    suffix = "pm" if hour24 >= 12 else "am"
    return f"{h12}{suffix}"


def format_short_date(dt):
    return f"{dt.strftime('%a')}, {dt.strftime('%b')} {dt.day}"


class WeatherColumns(BasePlugin):
    def generate_settings_template(self):
        template_params = super().generate_settings_template()
        template_params["api_key"] = {
            "required": True,
            "service": "OpenWeatherMap",
            "expected_key": "OPEN_WEATHER_MAP_SECRET",
        }
        template_params["style_settings"] = True
        return template_params

    def _weather_icon_path(self, filename):
        plugins_root = os.path.dirname(self.get_plugin_dir())
        return os.path.join(plugins_root, "weather", "icons", filename)

    def generate_image(self, settings, device_config):
        raw_lat = str(settings.get("latitude", "")).strip()
        raw_long = str(settings.get("longitude", "")).strip()
        if not raw_lat or not raw_long:
            raise RuntimeError("Latitude and Longitude are required.")
        try:
            lat = float(raw_lat)
            long = float(raw_long)
        except (ValueError, TypeError):
            raise RuntimeError("Latitude and Longitude must be valid numbers.")

        units = settings.get("units", "metric")
        if units not in UNITS:
            raise RuntimeError("Units must be metric, imperial, or standard.")

        weather_provider = settings.get("weatherProvider", "OpenMeteo")
        custom_title = str(settings.get("customTitle", "")).strip()
        timezone_name = device_config.get_config("timezone", default="America/New_York")
        time_format = device_config.get_config("time_format", default="12h")
        device_tz = pytz.timezone(timezone_name)

        try:
            if weather_provider == "OpenWeatherMap":
                api_key = device_config.load_env_key("OPEN_WEATHER_MAP_SECRET")
                if not api_key:
                    raise RuntimeError("OpenWeatherMap API Key not configured.")
                weather_data = self._fetch_owm_weather(api_key, units, lat, long)
                if settings.get("titleSelection", "location") == "location":
                    title = self._fetch_owm_location(api_key, lat, long)
                else:
                    title = custom_title or f"{lat:.2f}°, {long:.2f}°"
                if settings.get("weatherTimeZone", "locationTimeZone") == "locationTimeZone":
                    wtz = pytz.timezone(weather_data.get("timezone", timezone_name))
                else:
                    wtz = device_tz
                template_params = self._parse_owm_data(weather_data, wtz, units, time_format)
                template_params["title"] = title
            elif weather_provider == "OpenMeteo":
                weather_data = self._fetch_open_meteo(lat, long, units)
                template_params = self._parse_open_meteo(weather_data, device_tz, units, time_format)
                template_params["title"] = custom_title or f"{lat:.2f}°, {long:.2f}°"
            else:
                raise RuntimeError(f"Unknown weather provider: {weather_provider}")
        except RuntimeError:
            raise
        except Exception as exc:
            logger.error(f"{weather_provider} request failed: {exc}")
            raise RuntimeError(f"{weather_provider} request failure, please check logs.")

        dimensions = device_config.get_resolution()
        if device_config.get_config("orientation") == "vertical":
            dimensions = dimensions[::-1]

        template_params["plugin_settings"] = settings
        return self.render_image(
            dimensions,
            "weather_columns.html",
            "weather_columns.css",
            template_params,
        )

    def _enrich_hourly_bars(self, hourly_rows):
        if not hourly_rows:
            return []
        temps = [row["temperature"] for row in hourly_rows]
        min_t = min(temps)
        max_t = max(temps)
        span = max_t - min_t
        enriched = []
        for row in hourly_rows:
            ratio = 0.58 if span == 0 else (row["temperature"] - min_t) / span
            enriched.append(
                {
                    **row,
                    "bar_width_pct": round(32 + 38 * ratio, 1),
                    "bar_color": interpolate_temp_color(ratio),
                }
            )
        return enriched

    def _fetch_open_meteo(self, lat, long, units):
        url = (
            OPEN_METEO_FORECAST_URL.format(lat=lat, long=long)
            + f"&{OPEN_METEO_UNIT_PARAMS[units]}"
        )
        response = requests.get(url, timeout=30)
        if not 200 <= response.status_code < 300:
            logger.error(f"Open-Meteo request failed: {response.content}")
            raise RuntimeError("Failed to retrieve Open-Meteo weather data.")
        return response.json()

    def _parse_open_meteo(self, data, fallback_tz, units, time_format):
        is_standard = units == "standard"
        conv_temp = lambda t: round((t or 0) + 273.15) if is_standard else round(t or 0)

        tz_name = data.get("timezone")
        tz = pytz.timezone(tz_name) if tz_name else fallback_tz

        cur = data.get("current", {})
        hourly_raw = data.get("hourly", {})
        daily_raw = data.get("daily", {})

        cur_time_str = cur.get("time", "")
        try:
            cur_dt = datetime.fromisoformat(cur_time_str)
            if cur_dt.tzinfo is None:
                cur_dt = tz.localize(cur_dt)
        except ValueError:
            cur_dt = datetime.now(tz)

        current_hour24 = cur_dt.hour
        current_hour_label = format_hour_ampm(current_hour24, time_format)
        short_date = format_short_date(cur_dt)

        current_temp = conv_temp(cur.get("temperature_2m", 0))
        weather_code = int(cur.get("weather_code", 0) or 0)
        is_day = int(cur.get("is_day", 1) if cur.get("is_day") is not None else 1)

        hourly_times = hourly_raw.get("time", [])
        hourly_temps = hourly_raw.get("temperature_2m", [])
        hourly_pops = hourly_raw.get("precipitation_probability", [])
        hourly_uvis = hourly_raw.get("uv_index", [])

        prefix = cur_time_str[:13]
        start_idx = next((i for i, t in enumerate(hourly_times) if t.startswith(prefix)), 0)

        # Next 12 upcoming hours starting at currentHour + 1
        next_12 = []
        for i in range(start_idx + 1, min(start_idx + 13, len(hourly_times))):
            t_str = hourly_times[i]
            try:
                h_dt = datetime.fromisoformat(t_str)
                hour24 = h_dt.hour
            except ValueError:
                hour24 = i % 24
            pop = hourly_pops[i] if i < len(hourly_pops) and hourly_pops[i] is not None else 0
            temp_val = hourly_temps[i] if i < len(hourly_temps) and hourly_temps[i] is not None else cur.get("temperature_2m", 0)
            next_12.append(
                {
                    "time_label": format_hour_ampm(hour24, time_format),
                    "temperature": conv_temp(temp_val),
                    "precip_prob": max(0, min(100, round(pop))),
                }
            )

        daily_times = daily_raw.get("time", [])
        daily_highs = daily_raw.get("temperature_2m_max", [])
        daily_lows = daily_raw.get("temperature_2m_min", [])
        daily_codes = daily_raw.get("weather_code", [])
        daily_pops = daily_raw.get("precipitation_probability_max", [])
        daily_uvis = daily_raw.get("uv_index_max", [])

        today_high = conv_temp(daily_highs[0] if daily_highs else current_temp)
        today_low = conv_temp(daily_lows[0] if daily_lows else current_temp)
        today_rain_chance = max(
            0,
            min(
                100,
                round(
                    daily_pops[0]
                    if daily_pops and daily_pops[0] is not None
                    else max((h["precip_prob"] for h in next_12), default=0)
                ),
            ),
        )
        raw_uvi = (
            daily_uvis[0]
            if daily_uvis and daily_uvis[0] is not None
            else (hourly_uvis[start_idx] if start_idx < len(hourly_uvis) and hourly_uvis[start_idx] is not None else 0)
        )

        daily_forecast = []
        for idx in range(1, min(7, len(daily_times))):
            d_dt = datetime.strptime(daily_times[idx], "%Y-%m-%d")
            code = int(daily_codes[idx]) if idx < len(daily_codes) and daily_codes[idx] is not None else 0
            pop = daily_pops[idx] if idx < len(daily_pops) and daily_pops[idx] is not None else 0
            daily_forecast.append(
                {
                    "day": d_dt.strftime("%a"),
                    "icon": self._weather_icon_path(wmo_to_icon(code, 1)),
                    "precip_prob": max(0, min(100, round(pop))),
                    "high": conv_temp(daily_highs[idx] if idx < len(daily_highs) else current_temp),
                    "low": conv_temp(daily_lows[idx] if idx < len(daily_lows) else current_temp),
                }
            )

        unit_meta = UNITS[units]
        deg = "°" if unit_meta["show_degree"] else ""
        return {
            "short_date": short_date,
            "current_hour_label": current_hour_label,
            "current_temperature": current_temp,
            "degree_symbol": deg,
            "unit_letter": unit_meta["temperature"].replace("°", ""),
            "current_icon": self._weather_icon_path(wmo_to_icon(weather_code, is_day)),
            "condition_label": wmo_to_condition_label(weather_code),
            "today_high": today_high,
            "today_low": today_low,
            "current_humidity": round(cur.get("relative_humidity_2m") or 0),
            "today_rain_chance": today_rain_chance,
            "today_uvi": round(raw_uvi or 0),
            "hourly_forecast": self._enrich_hourly_bars(next_12),
            "daily_forecast": daily_forecast,
        }

    def _fetch_owm_weather(self, api_key, units, lat, long):
        url = OWM_WEATHER_URL.format(lat=lat, long=long, units=units, api_key=api_key)
        response = requests.get(url, timeout=30)
        if not 200 <= response.status_code < 300:
            logger.error(f"OpenWeatherMap request failed: {response.content}")
            raise RuntimeError("Failed to retrieve OpenWeatherMap weather data.")
        return response.json()

    def _fetch_owm_location(self, api_key, lat, long):
        url = OWM_GEOCODING_URL.format(lat=lat, long=long, api_key=api_key)
        response = requests.get(url, timeout=30)
        if not 200 <= response.status_code < 300:
            return f"{lat:.2f}°, {long:.2f}°"
        geo = response.json()
        if geo and geo[0].get("name"):
            return geo[0]["name"]
        return f"{lat:.2f}°, {long:.2f}°"

    def _parse_owm_data(self, data, tz, units, time_format):
        cur = data.get("current", {})
        cur_dt = datetime.fromtimestamp(cur.get("dt", datetime.now().timestamp()), tz=tz)
        current_hour24 = cur_dt.hour
        current_hour_label = format_hour_ampm(current_hour24, time_format)
        short_date = format_short_date(cur_dt)

        cur_weather = (cur.get("weather") or [{}])[0]
        raw_desc = cur_weather.get("description") or cur_weather.get("main") or "Partly Cloudy"
        condition_label = " ".join(w.capitalize() for w in raw_desc.split())

        hourly_raw = data.get("hourly", [])
        start_offset = 0
        if hourly_raw:
            first_dt = datetime.fromtimestamp(hourly_raw[0]["dt"], tz=tz)
            if first_dt.hour == current_hour24:
                start_offset = 1

        next_12 = []
        for h in hourly_raw[start_offset : start_offset + 12]:
            h_dt = datetime.fromtimestamp(h["dt"], tz=tz)
            next_12.append(
                {
                    "time_label": format_hour_ampm(h_dt.hour, time_format),
                    "temperature": round(h.get("temp", 0)),
                    "precip_prob": max(0, min(100, round((h.get("pop") or 0) * 100))),
                }
            )

        daily_raw = data.get("daily", [])
        today = daily_raw[0] if daily_raw else {}
        today_high = round(today.get("temp", {}).get("max", cur.get("temp", 0)))
        today_low = round(today.get("temp", {}).get("min", cur.get("temp", 0)))
        today_rain_chance = max(
            0,
            min(
                100,
                round((today.get("pop") or 0) * 100)
                if "pop" in today
                else max((h["precip_prob"] for h in next_12), default=0),
            ),
        )
        today_uvi = round(today.get("uvi", cur.get("uvi", 0)) or 0)

        daily_forecast = []
        for d in daily_raw[1:7]:
            d_dt = datetime.fromtimestamp(d["dt"], tz=tz)
            d_icon = (d.get("weather") or [{}])[0].get("icon", "02d")
            daily_forecast.append(
                {
                    "day": d_dt.strftime("%a"),
                    "icon": self._weather_icon_path(owm_icon_to_local(d_icon)),
                    "precip_prob": max(0, min(100, round((d.get("pop") or 0) * 100))),
                    "high": round(d.get("temp", {}).get("max", 0)),
                    "low": round(d.get("temp", {}).get("min", 0)),
                }
            )

        unit_meta = UNITS[units]
        deg = "°" if unit_meta["show_degree"] else ""
        return {
            "short_date": short_date,
            "current_hour_label": current_hour_label,
            "current_temperature": round(cur.get("temp", 0)),
            "degree_symbol": deg,
            "unit_letter": unit_meta["temperature"].replace("°", ""),
            "current_icon": self._weather_icon_path(owm_icon_to_local(cur_weather.get("icon", "02d"))),
            "condition_label": condition_label,
            "today_high": today_high,
            "today_low": today_low,
            "current_humidity": round(cur.get("humidity") or 0),
            "today_rain_chance": today_rain_chance,
            "today_uvi": today_uvi,
            "hourly_forecast": self._enrich_hourly_bars(next_12),
            "daily_forecast": daily_forecast,
        }
