"""Exchange rates the user enters for translating members into the reporting currency.

A rate says ``1 from_currency = rate to_currency``. Two kinds:

* ``closing``: at a date (``end_date``). Balance-sheet accounts are translated
  at the closing rate of the consolidation date.
* ``average``: for a period (``start_date``..``end_date``). P&L accounts are
  translated at the average rate of their period: the fiscal year to date for
  the trial balance, each calendar month for the P&L by month.

Lookups are exact: the closing rate for that date, the average rate for
exactly that period, from the member's currency to the reporting currency. An
inverse pair is not inverted and a nearby date is not used; a missing rate
stops the consolidation with :class:`~.errors.MissingRateError`, which lists
every rate needed. Rates are entered by people, so each row keeps who entered
it and when.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal

from ..storage import SnapshotStore
from .errors import ConsolidationError
from .group import check_currency, now_utc, read_rows, write_rows

CLOSING = "closing"
AVERAGE = "average"
RATE_SCALE = Decimal("1e-10")  # fx_rates.rate is DECIMAL(18,10)


@dataclass(frozen=True)
class FxRate:
    from_currency: str
    to_currency: str
    rate_type: str
    end_date: date
    rate: Decimal
    start_date: date | None = None
    note: str | None = None
    entered_by: str | None = None
    entered_at: datetime | None = None

    @property
    def key(self) -> tuple:
        return (self.from_currency, self.to_currency, self.rate_type, self.start_date, self.end_date)


@dataclass(frozen=True)
class NeededRate:
    from_currency: str
    to_currency: str
    rate_type: str
    end_date: date
    start_date: date | None = None

    def describe(self) -> str:
        pair = f"{self.from_currency}->{self.to_currency}"
        if self.rate_type == CLOSING:
            return f"closing {pair} rate at {self.end_date.isoformat()}"
        return f"average {pair} rate for {self.start_date.isoformat()}..{self.end_date.isoformat()}"


def check_rate(rate: FxRate) -> FxRate:
    check_currency(rate.from_currency)
    check_currency(rate.to_currency)
    if rate.from_currency == rate.to_currency:
        raise ConsolidationError(f"a rate from {rate.from_currency} to itself is always 1")
    if rate.rate_type not in (CLOSING, AVERAGE):
        raise ConsolidationError(f"rate_type must be {CLOSING} or {AVERAGE}, not {rate.rate_type!r}")
    if isinstance(rate.rate, float):
        raise ConsolidationError("refusing a float rate; pass a Decimal or the text")
    value = Decimal(str(rate.rate))
    if not value.is_finite() or value <= 0:
        raise ConsolidationError(f"rate must be positive, not {rate.rate}")
    if rate.rate_type == CLOSING and rate.start_date is not None:
        raise ConsolidationError("a closing rate has a date (end_date), not a period")
    if rate.rate_type == AVERAGE and (rate.start_date is None or rate.start_date > rate.end_date):
        raise ConsolidationError("an average rate needs start_date on or before end_date")
    return replace(rate, rate=value.quantize(RATE_SCALE))


class RateBook:
    """Exact lookups over a group's rates."""

    def __init__(self, rates: Iterable[FxRate]) -> None:
        self._rates = {r.key: r for r in rates}

    def get(self, needed: NeededRate) -> Decimal | None:
        found = self._rates.get((needed.from_currency, needed.to_currency, needed.rate_type, needed.start_date,
                                 needed.end_date))
        return found.rate if found else None

    @staticmethod
    def closing(from_currency: str, to_currency: str, as_of: date) -> NeededRate:
        return NeededRate(from_currency, to_currency, CLOSING, as_of)

    @staticmethod
    def average(from_currency: str, to_currency: str, start: date, end: date) -> NeededRate:
        return NeededRate(from_currency, to_currency, AVERAGE, end, start)


def load_fx_rates(store: SnapshotStore, group_id: str) -> list[FxRate]:
    return [FxRate(r["from_currency"], r["to_currency"], r["rate_type"], r["end_date"], r["rate"], r["start_date"],
                   r["note"], r["entered_by"], r["entered_at"]) for r in read_rows(store, group_id, "fx_rates")]


def _save(store: SnapshotStore, group_id: str, rates: Iterable[FxRate], action: str) -> None:
    rows = [{
        "tenant_id": group_id, "from_currency": r.from_currency, "to_currency": r.to_currency,
        "rate_type": r.rate_type, "start_date": r.start_date, "end_date": r.end_date, "rate": r.rate,
        "note": r.note, "entered_by": r.entered_by, "entered_at": r.entered_at,
        "source_ref": f"user:{r.entered_by or 'unknown'}",
    } for r in sorted(rates, key=lambda r: (r.from_currency, r.to_currency, r.rate_type, r.end_date,
                                             r.start_date or date.min))]
    write_rows(store, group_id, "fx_rates", rows, {"action": action})


def set_fx_rates(store: SnapshotStore, group_id: str, rates: Iterable[FxRate], *, entered_by: str,
                 now: datetime | None = None) -> list[FxRate]:
    """Add rates, replacing any with the same pair, kind and date or period."""
    stamp = now_utc(now)
    new = [replace(check_rate(r), entered_by=entered_by, entered_at=stamp) for r in rates]
    book = {r.key: r for r in load_fx_rates(store, group_id)}
    book.update({r.key: r for r in new})
    _save(store, group_id, book.values(), "set")
    return new


def delete_fx_rate(store: SnapshotStore, group_id: str, from_currency: str, to_currency: str, rate_type: str,
                   end_date: date, start_date: date | None = None) -> bool:
    book = {r.key: r for r in load_fx_rates(store, group_id)}
    if book.pop((from_currency, to_currency, rate_type, start_date, end_date), None) is None:
        return False
    _save(store, group_id, book.values(), "delete")
    return True
