from datetime import date

import pytest

from yoraito_core.period import (
    FiscalCalendar,
    month_bounds,
    parse_holidays,
    parse_period,
    quarter_bounds,
    year_bounds,
)


def test_month_quarter_year():
    assert month_bounds(2026, 2) == (date(2026, 2, 1), date(2026, 2, 28))
    assert month_bounds(2024, 2)[1] == date(2024, 2, 29)
    assert quarter_bounds(2026, 4) == (date(2026, 10, 1), date(2026, 12, 31))
    assert year_bounds(2026, 1) == (date(2026, 1, 1), date(2026, 12, 31))
    assert year_bounds(2026, 4) == (date(2026, 4, 1), date(2027, 3, 31))


def test_parse_period():
    assert parse_period("2026-10") == (2026, 10, None)
    assert parse_period("2026-Q4") == (2026, 1, 4)
    assert parse_period("2026") == (2026, 1, None)
    with pytest.raises(ValueError):
        parse_period("2026-13")
    with pytest.raises(ValueError):
        parse_period("October")


def test_calendar_bounds_and_key():
    cal = FiscalCalendar(start_month=4)
    assert cal.bounds("2026-10") == (date(2026, 10, 1), date(2026, 10, 31))
    assert cal.bounds("2026") == (date(2026, 4, 1), date(2027, 3, 31))
    assert cal.period_key(date(2026, 10, 15)) == "2026-10"
    assert cal.fiscal_year_key(date(2026, 2, 1)) == 2025
    assert cal.fiscal_year_key(date(2026, 5, 1)) == 2026


def test_working_days():
    cal = FiscalCalendar(holidays=parse_holidays(["2026-10-12"]))
    assert cal.is_working_day(date(2026, 10, 9)) is True
    assert cal.is_working_day(date(2026, 10, 10)) is False
    assert cal.is_working_day(date(2026, 10, 12)) is False
    assert cal.next_working_day(date(2026, 10, 10)) == date(2026, 10, 13)
    assert cal.prev_working_day(date(2026, 10, 13), include=False) == date(2026, 10, 9)
    assert cal.add_working_days(date(2026, 10, 9), 1) == date(2026, 10, 13)
    assert cal.add_working_days(date(2026, 10, 13), -1) == date(2026, 10, 9)
    assert cal.working_days_between(date(2026, 10, 1), date(2026, 10, 9)) == 6


def test_due_date():
    cal = FiscalCalendar()
    assert cal.resolve_due_date(date(2026, 10, 31), 0) == date(2026, 10, 31)
    assert cal.resolve_due_date(date(2026, 10, 31), 5) == date(2026, 11, 6)
    assert cal.resolve_due_date(date(2026, 10, 31), 5, "calendar_day") == date(2026, 11, 5)
    with pytest.raises(ValueError):
        cal.resolve_due_date(date(2026, 10, 31), 5, "hour")


def test_holiday_parsing():
    assert parse_holidays(["2026-12-25", "2027-01-01"]) == frozenset({date(2026, 12, 25), date(2027, 1, 1)})
    with pytest.raises(ValueError):
        parse_holidays(["25/12/2026"])
