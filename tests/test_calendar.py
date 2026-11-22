from datetime import date

import pytest

from yoraito_core.calendar import CloseTask, build_close_calendar, calendar_for, country_holidays
from yoraito_core.period import FiscalCalendar, parse_holidays


def test_close_calendar_working_days():
    cal = FiscalCalendar(holidays=parse_holidays(["2026-12-25", "2027-01-01"]))
    tasks = [CloseTask("bank recs", 5), CloseTask("sign-off", 6), CloseTask("reporting", 2, "calendar_day")]
    dates = {item.task.name: item.due for item in build_close_calendar(date(2026, 12, 23), tasks, cal)}
    assert dates["bank recs"] == date(2026, 12, 31)
    assert dates["sign-off"] == date(2027, 1, 4)
    assert dates["reporting"] == date(2026, 12, 25)


def test_country_holidays_if_installed():
    pytest.importorskip("holidays")
    found = country_holidays("US", [2026])
    assert date(2026, 7, 4) in found or date(2026, 7, 3) in found
    cal = calendar_for("US", [2026])
    assert any(day.year == 2026 for day in cal.holidays)
