"""Foreign exchange rates with an explicit source and date.

No network call and no implicit "today". A rate is a fact with an as-of date, and a translation says
which rate it used. Direct and inverse rates are both accepted; a cross rate is not invented.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Iterable, Protocol, Sequence


class RateNotFound(LookupError):
    pass


class RateProvider(Protocol):
    """A source of rates. The caller decides the date range and the pairs."""

    def rates(self, base: str, quote: str, start: date, end: date) -> Iterable["Rate"]:
        ...


@dataclass(frozen=True)
class Rate:
    base: str
    quote: str
    rate: Decimal
    as_of: date
    source: str = ""

    def __post_init__(self):
        if self.rate <= 0:
            raise ValueError("rate must be positive")


class RateTable:
    def __init__(self, rates: Iterable[Rate] = ()) -> None:
        self._rates: list[Rate] = []
        for rate in rates:
            self.add(rate)

    def add(self, rate: Rate) -> None:
        self._rates.append(rate)

    def get(self, base: str, quote: str, as_of: date | None = None) -> Rate:
        base, quote = base.upper(), quote.upper()
        if base == quote:
            return Rate(base, quote, Decimal("1"), as_of or date.today(), "identity")
        candidates = [r for r in self._rates
                      if (r.base == base and r.quote == quote) or (r.base == quote and r.quote == base)]
        if as_of:
            candidates = [r for r in candidates if r.as_of <= as_of]
        if not candidates:
            raise RateNotFound(f"no rate {base}/{quote}" + (f" on or before {as_of}" if as_of else ""))
        best = max(candidates, key=lambda r: r.as_of)
        if best.base == base:
            return best
        return Rate(base, quote, (Decimal("1") / best.rate), best.as_of, best.source + " (inverse)")

    def translate(self, amount: object, base: str, quote: str, as_of: date | None = None,
                  scale: int = 4) -> Decimal:
        value = amount if isinstance(amount, Decimal) else Decimal(str(amount))
        rate = self.get(base, quote, as_of)
        return (value * rate.rate).quantize(Decimal(1).scaleb(-scale), rounding=ROUND_HALF_UP)

    def add_from_provider(self, provider: RateProvider, pairs: Sequence[tuple[str, str]],
                          start: date, end: date) -> int:
        added = 0
        for base, quote in pairs:
            for rate in provider.rates(base, quote, start, end):
                self.add(rate)
                added += 1
        return added

    def history(self, base: str, quote: str) -> list[Rate]:
        return sorted((r for r in self._rates if {r.base, r.quote} == {base.upper(), quote.upper()}),
                      key=lambda r: r.as_of)
