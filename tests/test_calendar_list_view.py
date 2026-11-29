import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from plugins.calendar.calendar import Calendar  # noqa: E402


def test_list_view_can_run_into_the_next_month():
    plugin = Calendar({"id": "calendar"})
    on = {"listNextMonth": "true"}
    start, end = plugin.get_view_range("listMonth", datetime(2026, 11, 29, 10), on)
    assert (start, end) == (datetime(2026, 11, 29), datetime(2027, 1, 1))
    start, end = plugin.get_view_range("listMonth", datetime(2026, 12, 27, 10), on)
    assert end == datetime(2027, 2, 1)
    # off (and lists saved before the option): unchanged range
    start, end = plugin.get_view_range("listMonth", datetime(2026, 11, 29, 10), {})
    assert end == datetime(2027, 1, 3)
