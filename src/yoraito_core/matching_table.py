"""Build matching records from plain rows, then use the shared engine.

A table is a list of dictionaries, or anything with ``to_dict("records")``, such as a pandas
DataFrame. Columns are inferred by name, or supplied explicitly. The result is the same
:class:`yoraito_core.matching.Result` the engine already returns, so the caller keeps ids and can map
them back to rows.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Iterable, Mapping

from .matching import Match, Matcher, Record, Result, Rule, parse_amount

_AMOUNT = re.compile(r"(amount|amt|value|total|debit|credit|balance)", re.IGNORECASE)
_DATE = re.compile(r"(date|posted|transaction_date|value_date|txn_date)", re.IGNORECASE)
_DESCRIPTION = re.compile(r"(description|memo|narrative|details|particulars|text)", re.IGNORECASE)
_REFERENCE = re.compile(r"(reference|ref|check|cheque|invoice|doc|number)", re.IGNORECASE)
_ID = re.compile(r"(^id$|transaction_id|txn_id|line_id|entry_id)", re.IGNORECASE)

_DATE_FORMATS = ("%Y-%m-%d", "%m/%d/%Y", "%d/%m/%Y", "%Y/%m/%d", "%d-%m-%Y")


@dataclass(frozen=True)
class ColumnMap:
    amount: str
    id: str | None = None
    date: str | None = None
    description: str | None = None
    reference: str | None = None


def _find(columns: Iterable[str], pattern: re.Pattern) -> str | None:
    for name in columns:
        if pattern.search(str(name)):
            return str(name)
    return None


def infer_columns(columns: Iterable[str]) -> ColumnMap:
    columns = list(columns)
    amount = _find(columns, _AMOUNT)
    if not amount:
        raise ValueError(f"no amount column in {columns}")
    return ColumnMap(
        amount=amount,
        id=_find(columns, _ID),
        date=_find(columns, _DATE),
        description=_find(columns, _DESCRIPTION),
        reference=_find(columns, _REFERENCE),
    )


def _as_date(value: Any) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()[:10]
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def records_from_rows(rows: Iterable[Any], columns: ColumnMap | None = None) -> list[Record]:
    rows = [row if isinstance(row, Mapping) else dict(row) for row in rows]
    if not rows:
        return []
    columns = columns or infer_columns(rows[0].keys())
    out = []
    for index, row in enumerate(rows):
        amount = row.get(columns.amount)
        if amount in (None, ""):
            continue
        record_id = str(row.get(columns.id)) if columns.id and row.get(columns.id) is not None else str(index)
        out.append(Record(
            id=record_id,
            amount=parse_amount(amount),
            date=_as_date(row.get(columns.date)) if columns.date else None,
            description=str(row.get(columns.description) or "") if columns.description else "",
            reference=str(row.get(columns.reference) or "") if columns.reference else "",
        ))
    return out


def match_tables(left_rows: Iterable[Any], right_rows: Iterable[Any],
                 left_columns: ColumnMap | None = None, right_columns: ColumnMap | None = None,
                 rule: Rule | None = None) -> Result:
    return Matcher(rule).match(
        records_from_rows(left_rows, left_columns),
        records_from_rows(right_rows, right_columns),
    )
