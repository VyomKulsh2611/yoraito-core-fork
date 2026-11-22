"""Currency codes, scaled amounts and balance aggregation.

Money is a decimal, never a float. A scaled integer is the wire and database form: an amount times
10^scale, so a balance sums exactly and survives JSON. This is the same idea the close uses for
ledger balances, without the database.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Iterable, Mapping

_ISO = re.compile(r"^[A-Z]{3}$")
DEFAULT_SCALE = 4


def normalize_currency(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip().upper()
    return text if _ISO.match(text) else None


def shared_currency(values: Iterable[object]) -> tuple[str | None, int]:
    codes = {code for code in (normalize_currency(v) for v in values) if code}
    if not codes:
        return None, 0
    return (next(iter(codes)) if len(codes) == 1 else None), len(codes)


def functional_currency(entity_currencies: Iterable[object], client_currency: object = None) -> str | None:
    client = normalize_currency(client_currency)
    if client:
        return client
    shared, _ = shared_currency(entity_currencies)
    if shared:
        return shared
    codes = sorted({code for code in (normalize_currency(v) for v in entity_currencies) if code})
    return codes[0] if codes else None


def to_scaled(value: object, scale: int = DEFAULT_SCALE) -> int:
    if isinstance(value, bool) or value is None:
        raise ValueError(f"not an amount: {value!r}")
    amount = value if isinstance(value, Decimal) else Decimal(str(value))
    return int((amount * (Decimal(10) ** scale)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def from_scaled(value: int, scale: int = DEFAULT_SCALE) -> Decimal:
    return (Decimal(int(value)) / (Decimal(10) ** scale)).quantize(Decimal(1).scaleb(-scale), rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class CurrencyBalance:
    currency: str
    amount: Decimal
    rows: int


def aggregate_balances(rows: Iterable[Mapping], amount_key: str = "amount", currency_key: str = "currency",
                       status_key: str = "status", excluded_statuses: Iterable[str] = ("void", "draft")) -> dict[str, CurrencyBalance]:
    excluded = {str(s).lower() for s in excluded_statuses}
    totals: dict[str, Decimal] = {}
    counts: dict[str, int] = {}
    for row in rows:
        if status_key and str(row.get(status_key, "")).lower() in excluded:
            continue
        code = normalize_currency(row.get(currency_key))
        if not code:
            continue
        amount = row.get(amount_key)
        if amount in (None, ""):
            continue
        value = amount if isinstance(amount, Decimal) else Decimal(str(amount))
        totals[code] = totals.get(code, Decimal("0")) + value
        counts[code] = counts.get(code, 0) + 1
    return {code: CurrencyBalance(code, total.quantize(Decimal("0.0001")), counts[code])
            for code, total in sorted(totals.items())}
