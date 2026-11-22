"""Close calendars and country holidays.

A period end is a date. A close task is "five working days after it". This module turns one into the
other, with weekends and holidays, and loads country holidays from the optional ``holidays`` package
when it is installed.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Iterable

from .period import FiscalCalendar


def country_holidays(country: str, years: Iterable[int]) -> frozenset[date]:
    try:
        import holidays as holidays_lib
    except ImportError as error:
        raise ImportError("country_holidays needs holidays: pip install 'yoraito-core[period]'") from error
    found = holidays_lib.country_holidays(country, years=list(years))
    return frozenset(found.keys())


@dataclass(frozen=True)
class CloseTask:
    name: str
    offset: int
    basis: str = "working_day"
    owner: str = ""
    depends_on: tuple[str, ...] = ()


@dataclass
class TaskDate:
    task: CloseTask
    due: date

    def to_dict(self) -> dict:
        return {"task": self.task.name, "due": self.due.isoformat(), "owner": self.task.owner}


def build_close_calendar(period_end: date, tasks: Iterable[CloseTask],
                         calendar: FiscalCalendar | None = None) -> list[TaskDate]:
    calendar = calendar or FiscalCalendar()
    out = []
    for task in tasks:
        if task.basis not in {"working_day", "calendar_day"}:
            raise ValueError(f"unknown basis: {task.basis!r}")
        out.append(TaskDate(task, calendar.resolve_due_date(period_end, task.offset, task.basis)))
    return out


def calendar_for(country: str | None, years: Iterable[int], scheme=None,
                 start_month: int = 1, weekend_days: frozenset[int] = frozenset({5, 6})) -> FiscalCalendar:
    holidays = country_holidays(country, years) if country else frozenset()
    return FiscalCalendar(start_month=start_month, weekend_days=weekend_days,
                          holidays=holidays, scheme=scheme)
