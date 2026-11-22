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


@dataclass(frozen=True)
class FiscalCalendar:
    """A fiscal calendar. Defaults to calendar months and a Saturday/Sunday weekend."""

    start_month: int = 1
    weekend_days: frozenset[int] = field(default_factory=lambda: frozenset({5, 6}))
    holidays: frozenset[date] = field(default_factory=frozenset)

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
