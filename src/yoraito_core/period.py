"""Periods, fiscal years and working-day arithmetic.

Every finance tool has to answer the same questions: which dates does this period cover, is this a
working day, and when is the due date. The paid close and the agents runtime both carry a version of
this; the tools carry fragments. This is the shared one.

Supported period keys: ``YYYY-MM``, ``YYYY-Qn`` and ``YYYY`` (a fiscal year, starting at
``FiscalCalendar.start_month``). A single day is not a period.

Weekdays use Python's convention: Monday is 0, Sunday is 6.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field
from datetime import date, timedelta

_MONTH = re.compile(r"^(\d{4})-(\d{2})$")
_QUARTER = re.compile(r"^(\d{4})-Q([1-4])$", re.IGNORECASE)
_YEAR = re.compile(r"^(\d{4})$")
_WEEK = re.compile(r"^(\d{4})-W(\d{1,2})$", re.IGNORECASE)
_P445 = re.compile(r"^(\d{4})-P(\d{1,2})$", re.IGNORECASE)


def month_bounds(year: int, month: int) -> tuple[date, date]:
    if not 1 <= month <= 12:
        raise ValueError(f"month out of range: {month}")
    last = calendar.monthrange(year, month)[1]
    return date(year, month, 1), date(year, month, last)


def quarter_bounds(year: int, quarter: int) -> tuple[date, date]:
    if not 1 <= quarter <= 4:
        raise ValueError(f"quarter out of range: {quarter}")
    start_month = 3 * (quarter - 1) + 1
    return month_bounds(year, start_month)[0], month_bounds(year, start_month + 2)[1]


def year_bounds(year: int, start_month: int = 1) -> tuple[date, date]:
    if not 1 <= start_month <= 12:
        raise ValueError(f"start_month out of range: {start_month}")
    start = date(year, start_month, 1)
    end = date(year + 1, start_month, 1) - timedelta(days=1)
    return start, end


def parse_period(period: str) -> tuple[int, int, int | None]:
    """Return ``(year, month, quarter)``. Month is 1 for a quarter or a year key."""
    text = (period or "").strip()
    if match := _MONTH.match(text):
        year, month = int(match.group(1)), int(match.group(2))
        month_bounds(year, month)
        return year, month, None
    if match := _QUARTER.match(text):
        return int(match.group(1)), 1, int(match.group(2))
    if match := _YEAR.match(text):
        return int(match.group(1)), 1, None
    raise ValueError(f"unsupported period: {period!r}")


class MonthlyScheme:
    """Calendar months, quarters and years, with a configurable fiscal-year start."""

    def __init__(self, start_month: int = 1) -> None:
        self.start_month = start_month

    def bounds(self, period: str) -> tuple[date, date]:
        year, month, quarter = parse_period(period)
        if _YEAR.match(period.strip()):
            return year_bounds(year, self.start_month)
        if quarter is not None:
            return quarter_bounds(year, quarter)
        return month_bounds(year, month)

    def period_key(self, day: date) -> str:
        return f"{day.year:04d}-{day.month:02d}"

    def fiscal_year_key(self, day: date) -> int:
        return day.year if day.month >= self.start_month else day.year - 1


class WeeklyScheme:
    """ISO weeks: ``YYYY-Www``, Monday to Sunday."""

    def bounds(self, period: str) -> tuple[date, date]:
        match = _WEEK.match((period or "").strip())
        if not match:
            raise ValueError(f"not an ISO week: {period!r}")
        start = date.fromisocalendar(int(match.group(1)), int(match.group(2)), 1)
        return start, start + timedelta(days=6)

    def period_key(self, day: date) -> str:
        year, week, _ = day.isocalendar()
        return f"{year:04d}-W{week:02d}"

    def fiscal_year_key(self, day: date) -> int:
        return day.isocalendar()[0]


class FourFourFiveScheme:
    """Twelve periods of 4, 4 and 5 weeks per quarter, from a fiscal-year start.

    Period 12 absorbs the extra day or two so the year is covered exactly.
    """

    _FULL = (28, 28, 35) * 4

    def __init__(self, start_month: int = 1) -> None:
        self.start_month = start_month

    def _year_start(self, year: int) -> date:
        return date(year, self.start_month, 1)

    def _lengths(self, year: int) -> list[int]:
        total = (year_bounds(year, self.start_month)[1] - self._year_start(year)).days + 1
        lengths = list(self._FULL)
        lengths[-1] += total - sum(lengths)
        return lengths

    def bounds(self, period: str) -> tuple[date, date]:
        match = _P445.match((period or "").strip())
        if not match:
            raise ValueError(f"not a 4-4-5 period: {period!r}")
        year, index = int(match.group(1)), int(match.group(2))
        lengths = self._lengths(year)
        if not 1 <= index <= len(lengths):
            raise ValueError(f"period out of range: {period!r}")
        start = self._year_start(year) + timedelta(days=sum(lengths[: index - 1]))
        return start, start + timedelta(days=lengths[index - 1] - 1)

    def period_key(self, day: date) -> str:
        year = day.year if day.month >= self.start_month else day.year - 1
        offset = (day - self._year_start(year)).days
        total = 0
        for index, length in enumerate(self._lengths(year), start=1):
            if offset < total + length:
                return f"{year:04d}-P{index:02d}"
            total += length
        return f"{year:04d}-P12"

    def fiscal_year_key(self, day: date) -> int:
        return day.year if day.month >= self.start_month else day.year - 1


@dataclass(frozen=True)
class FiscalCalendar:
    """A fiscal calendar. The default is calendar months and a Saturday/Sunday weekend.

    Pass ``scheme`` for weekly or 4-4-5 periods. The working-day methods are independent of it.
    """

    start_month: int = 1
    weekend_days: frozenset[int] = field(default_factory=lambda: frozenset({5, 6}))
    holidays: frozenset[date] = field(default_factory=frozenset)
    scheme: object | None = None

    def _scheme(self):
        return self.scheme or MonthlyScheme(self.start_month)

    def bounds(self, period: str) -> tuple[date, date]:
        return self._scheme().bounds(period)

    def period_key(self, day: date) -> str:
        return self._scheme().period_key(day)

    def fiscal_year_key(self, day: date) -> int:
        return self._scheme().fiscal_year_key(day)

    def is_working_day(self, day: date) -> bool:
        return day.weekday() not in self.weekend_days and day not in self.holidays

    def next_working_day(self, day: date, include: bool = True) -> date:
        current = day if include else day + timedelta(days=1)
        while not self.is_working_day(current):
            current += timedelta(days=1)
        return current

    def prev_working_day(self, day: date, include: bool = True) -> date:
        current = day if include else day - timedelta(days=1)
        while not self.is_working_day(current):
            current -= timedelta(days=1)
        return current

    def add_working_days(self, day: date, count: int) -> date:
        """Move ``count`` working days forward (or back, if negative). Zero returns the day itself."""
        current = day
        step = 1 if count >= 0 else -1
        remaining = abs(count)
        while remaining:
            current += timedelta(days=step)
            if self.is_working_day(current):
                remaining -= 1
        return current

    def working_days_between(self, start: date, end: date) -> int:
        if end < start:
            return -self.working_days_between(end, start)
        total = 0
        current = start
        while current < end:
            if self.is_working_day(current):
                total += 1
            current += timedelta(days=1)
        return total

    def resolve_due_date(self, period_end: date, offset: int, basis: str = "working_day") -> date:
        if basis not in {"working_day", "calendar_day"}:
            raise ValueError(f"unknown basis: {basis!r}")
        if basis == "calendar_day":
            return period_end + timedelta(days=offset)
        return self.add_working_days(period_end, offset)


def parse_holidays(values: list[str] | tuple[str, ...]) -> frozenset[date]:
    days = []
    for value in values:
        text = str(value).strip()
        try:
            days.append(date.fromisoformat(text[:10]))
        except ValueError as error:
            raise ValueError(f"not an ISO date: {value!r}") from error
    return frozenset(days)
