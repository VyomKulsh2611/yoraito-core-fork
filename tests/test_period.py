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


def test_weekly_scheme():
    from yoraito_core.period import WeeklyScheme

    scheme = WeeklyScheme()
    start, end = scheme.bounds("2026-W43")
    assert (end - start).days == 6
    assert start.weekday() == 0
    assert scheme.period_key(start) == "2026-W43"
    assert scheme.bounds(scheme.period_key(date(2026, 10, 21))) == scheme.bounds("2026-W43")


def test_four_four_five_scheme():
    from yoraito_core.period import FourFourFiveScheme

    scheme = FourFourFiveScheme(start_month=1)
    assert (scheme.bounds("2026-P01")[1] - scheme.bounds("2026-P01")[0]).days + 1 == 28
    assert (scheme.bounds("2026-P02")[1] - scheme.bounds("2026-P02")[0]).days + 1 == 28
    assert (scheme.bounds("2026-P03")[1] - scheme.bounds("2026-P03")[0]).days + 1 == 35
    assert scheme.bounds("2026-P12")[1] == date(2026, 12, 31)
    assert scheme.period_key(date(2026, 1, 1)) == "2026-P01"
    assert scheme.period_key(date(2026, 12, 31)) == "2026-P12"


def test_calendar_accepts_a_scheme():
    from yoraito_core.period import WeeklyScheme

    cal = FiscalCalendar(scheme=WeeklyScheme())
    assert cal.period_key(date(2026, 10, 21)) == "2026-W43"
    assert cal.is_working_day(date(2026, 10, 21))
