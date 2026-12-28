import sys
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
import pytz
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from plugins.custom_calendar import calendar_renderer
from plugins.custom_calendar.custom_calendar import CustomCalendar

TZ = pytz.timezone("America/New_York")
NOW = TZ.localize(datetime(2026, 12, 28, 17, 0))


@pytest.fixture
def plugin():
    return CustomCalendar({"id": "custom_calendar"})


def ics(*events):
    body = "".join(f"BEGIN:VEVENT\r\nUID:{i}\r\n{e}\r\nEND:VEVENT\r\n" for i, e in enumerate(events))
    return f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:test\r\n{body}END:VCALENDAR\r\n"


def titles(plugin, text):
    days = plugin.build_days([("url", "#b51a00")], [text], NOW, TZ, 16)
    return [[e["title"] for e in d["all_day_events"] + d["timed_events"]] for d in days]


def page(days, **weather):
    return {
        "day_name": "Monday", "full_date": "December 28, 2026", "weather": weather or None,
        "days": days, "start_hour": 6, "end_hour": 22, "total_hours": 16, "now_hour": 17,
    }


def test_relevant_events_survive_and_distant_ones_are_cut(plugin):
    text = ics(
        "SUMMARY:Today\r\nDTSTART:20261228T140000Z\r\nDTEND:20261228T150000Z",
        "SUMMARY:Ancient\r\nDTSTART:20190101T140000Z\r\nDTEND:20190101T150000Z",
        "SUMMARY:Far off\r\nDTSTART:20270601T140000Z\r\nDTEND:20270601T150000Z",
        "SUMMARY:Weekly\r\nDTSTART:20190107T140000Z\r\nDTEND:20190107T150000Z\r\nRRULE:FREQ=WEEKLY",
        "SUMMARY:Long trip\r\nDTSTART;VALUE=DATE:20261201\r\nDTEND;VALUE=DATE:20270115",
    )
    trimmed = plugin._drop_distant_events(text, NOW, NOW + timedelta(days=5))
    assert "Ancient" not in trimmed and "Far off" not in trimmed
    assert trimmed.endswith("END:VCALENDAR\r\n")

    result = titles(plugin, text)
    assert sorted(result[0]) == ["Long trip", "Today", "Weekly"]
    assert all(day == ["Long trip"] for day in result[1:])


def test_repeating_events_are_only_cut_when_out_of_view(plugin):
    text = ics(
        "SUMMARY:Finished\r\nDTSTART:20200106T140000Z\r\nDTEND:20200106T150000Z\r\nRRULE:FREQ=WEEKLY;UNTIL=20210101T000000Z",
        "SUMMARY:Ongoing\r\nDTSTART:20200106T140000Z\r\nDTEND:20200106T150000Z\r\nRRULE:FREQ=WEEKLY;UNTIL=20280101T000000Z",
    )
    # Monday's event was moved to a far-off date, so it must not show on Monday
    text = text.replace("END:VCALENDAR", (
        "BEGIN:VEVENT\r\nUID:1\r\nSUMMARY:Moved\r\nRECURRENCE-ID:20261228T140000Z\r\n"
        "DTSTART:20270315T140000Z\r\nDTEND:20270315T150000Z\r\nEND:VEVENT\r\nEND:VCALENDAR"
    ))
    trimmed = plugin._drop_distant_events(text, NOW, NOW + timedelta(days=5))
    assert "Finished" not in trimmed and "Ongoing" in trimmed and "Moved" in trimmed
    assert titles(plugin, text) == [[], [], [], [], []]


def test_unchanged_calendar_is_not_parsed_again(plugin, monkeypatch):
    event = "SUMMARY:{}\r\nDTSTAMP:{}\r\nDTSTART:20261228T140000Z\r\nDTEND:20261228T150000Z"
    parses = []
    parse = plugin._parse_calendar
    monkeypatch.setattr(plugin, "_parse_calendar", lambda *a: parses.append(1) or parse(*a))
    for title, stamp in [("Cache A", "20261228T100000Z"), ("Cache A", "20261228T103000Z"), ("Cache B", "20261228T103000Z")]:
        assert titles(plugin, ics(event.format(title, stamp)))[0] == [title]
    assert len(parses) == 2


def test_failed_download_does_not_hide_other_calendars(plugin):
    text = ics("SUMMARY:Today\r\nDTSTART:20261228T140000Z\r\nDTEND:20261228T150000Z")
    days = plugin.build_days([("a", "#ff0000"), ("b", "#0000ff")], [None, text], NOW, TZ, 16)
    assert [e["title"] for e in days[0]["timed_events"]] == ["Today"]


@pytest.mark.parametrize("size", [(1600, 1200), (1200, 1600), (800, 480), (480, 800), (600, 448)])
@pytest.mark.parametrize("title", [
    "", "   ", "Party 🎉 👨‍👩‍👧", "日本語のとても長い予定のタイトル", "x" * 200, "one\ntwo", "a-b-" * 30, "--",
])
def test_draws_any_title_at_any_size(plugin, size, title):
    text = ics(
        f"SUMMARY:{title.replace(chr(10), chr(92) + 'n')}\r\nDTSTART:20261228T140000Z\r\nDTEND:20261228T150000Z",
        f"SUMMARY:{title.replace(chr(10), chr(92) + 'n')}\r\nDTSTART;VALUE=DATE:20261228",
    )
    days = plugin.build_days([("url", "#b51a00")], [text], NOW, TZ, 16)
    image, _ = calendar_renderer.render_page(size, page(days), {})
    assert image.size == size and image.mode == "RGB"


def test_wrapped_lines_fit_and_keep_all_text():
    style = calendar_renderer.TextStyle(20, bold=True)
    text = "Supercalifragilisticexpialidocious follow-up with everyone"
    lines = style.wrap(text, 120)
    assert all(style.width(line) <= 120 for line in lines)
    assert "".join(lines).replace(" ", "") == text.replace(" ", "")


@pytest.mark.parametrize("settings,direct", [
    ({}, True),
    ({"selectedFrame": "None", "backgroundOption": "color"}, True),
    ({"selectedFrame": "Corner"}, False),
    ({"backgroundOption": "image"}, False),
])
def test_unsupported_styles_use_chromium(settings, direct):
    assert calendar_renderer.supports(settings) is direct


def test_drawing_error_falls_back_to_chromium(plugin, monkeypatch):
    def broken(*args):
        raise ValueError("boom")

    monkeypatch.setattr(calendar_renderer, "render_page", broken)
    monkeypatch.setattr(plugin, "render_image", lambda *args: "from chromium")
    assert plugin.draw((800, 480), {}, {"catMode": "none"}) == "from chromium"


def test_cats_only_move_when_the_rest_of_the_page_changes(plugin, monkeypatch):
    drawn = []

    def new_cats(settings):
        drawn.append(1)
        return Image.new("RGBA", (50, 50), (len(drawn) * 20, 0, 0, 255))

    monkeypatch.setattr(plugin, "get_cat_image", new_cats)

    def refresh(**changes):
        days = plugin.build_days([], [], NOW, TZ, 16)
        data = {**page(days, temp_f=49, feels_like_f=39, humidity=96, condition_text="Rain"), **changes}
        return plugin.draw((1600, 1200), data, {"catMode": "room"}).tobytes()

    first = refresh()
    assert refresh() == first and len(drawn) == 1
    next_hour = refresh(now_hour=18)
    assert next_hour != first and len(drawn) == 2
    warmer = {"temp_f": 50, "feels_like_f": 39, "humidity": 96, "condition_text": "Rain"}
    refresh(now_hour=18, weather=warmer)
    assert len(drawn) == 3


def test_current_hour_is_highlighted_today_only(plugin):
    def yellow_columns(hour):
        data = {**page(plugin.build_days([], [], NOW, TZ, 16)), "now_hour": hour}
        image, _ = calendar_renderer.render_page((1600, 1200), data, {})
        pixels = np.array(image)
        return np.flatnonzero((pixels == calendar_renderer.NOW_YELLOW).all(axis=2).any(axis=0))

    columns = yellow_columns(17)
    assert 738 <= columns.min() and columns.max() <= 906
    assert not len(yellow_columns(3))  # outside the visible hours
