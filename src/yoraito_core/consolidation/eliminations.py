"""Manual intercompany elimination entries.

An entry is a balanced journal in the reporting currency, by standard code,
with a date and a description, e.g. on 31 March: debit 2400 Intercompany
Payable 5,000, credit 1400 Intercompany Receivable 5,000. Entries are kept in
the group's ``eliminations`` dataset and appear as the Eliminations column of
the consolidated trial balance and reports.

Entries behave like postings in a ledger of their own:

* the trial balance as of a date includes balance-sheet lines dated on or
  before it, and P&L lines dated in the fiscal year to date; P&L lines from
  earlier fiscal years go to the chart's ``retained_earnings`` account, as a
  member's own trial balance rolls up earlier years' profit;
* the P&L by month includes P&L lines dated in each month.

So a balance-sheet elimination stays in place until another entry reverses
it; post the change each period (or reverse and post again).

Automatic intercompany matching (finding the two sides of an intercompany
balance in the members' ledgers) is out of scope; entries are entered by a
person.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from ..money import SCALE, parse_amount
from ..storage import SnapshotStore
from .errors import ConsolidationError
from .group import load_chart, load_group, now_utc, read_rows, write_rows

ZERO = Decimal(0)


@dataclass(frozen=True)
class EliminationLine:
    standard_code: str
    debit: Decimal = ZERO
    credit: Decimal = ZERO
    memo: str | None = None

    @property
    def amount(self) -> Decimal:
        """Debit-positive."""
        return self.debit - self.credit


@dataclass(frozen=True)
class EliminationEntry:
    entry_id: str
    entry_date: date
    description: str
    lines: tuple[EliminationLine, ...]
    currency: str
    created_by: str | None = None
    created_at: datetime | None = None


def load_eliminations(store: SnapshotStore, group_id: str) -> list[EliminationEntry]:
    entries: dict[str, list[dict]] = {}
    for row in read_rows(store, group_id, "eliminations"):
        entries.setdefault(row["entry_id"], []).append(row)
    out = []
    for entry_id, rows in entries.items():
        rows.sort(key=lambda r: r["line_number"])
        first = rows[0]
        out.append(EliminationEntry(entry_id, first["entry_date"], first["description"], tuple(
            EliminationLine(r["standard_code"], r["debit"], r["credit"], r["memo"]) for r in rows),
            first["currency"], first["created_by"], first["created_at"]))
    return sorted(out, key=lambda e: (e.entry_date, e.entry_id))


def _save(store: SnapshotStore, group_id: str, entries: Iterable[EliminationEntry], action: str) -> None:
    rows = [{
        "tenant_id": group_id, "entry_id": e.entry_id, "entry_date": e.entry_date, "description": e.description,
        "line_number": i, "standard_code": line.standard_code, "debit": line.debit, "credit": line.credit,
        "currency": e.currency, "memo": line.memo, "created_by": e.created_by, "created_at": e.created_at,
        "source_ref": f"user:{e.created_by or 'unknown'}",
    } for e in sorted(entries, key=lambda e: (e.entry_date, e.entry_id)) for i, line in enumerate(e.lines, start=1)]
    write_rows(store, group_id, "eliminations", rows, {"action": action})


def _amount(value) -> Decimal:
    amount = parse_amount(value) if not isinstance(value, Decimal) else value.quantize(SCALE)
    if amount < 0:
        raise ConsolidationError("elimination amounts are positive; put a negative debit in credit")
    return amount


def add_elimination(store: SnapshotStore, group_id: str, entry_date: date, description: str,
                    lines: Iterable[EliminationLine], *, created_by: str, entry_id: str | None = None,
                    now: datetime | None = None) -> EliminationEntry:
    """Store a balanced entry. With ``entry_id`` of an existing entry, replace it."""
    group = load_group(store, group_id)
    chart = load_chart(store, group_id)
    if not (description or "").strip():
        raise ConsolidationError("an elimination entry needs a description")
    clean = []
    for line in lines:
        debit, credit = _amount(line.debit), _amount(line.credit)
        if line.standard_code not in chart:
            raise ConsolidationError(f"{line.standard_code} is not in the standard chart {chart.name}")
        if (debit == 0) == (credit == 0):
            raise ConsolidationError(f"each line is a debit or a credit, not both or neither ({line.standard_code})")
        clean.append(EliminationLine(line.standard_code, debit, credit, line.memo))
    if len(clean) < 2:
        raise ConsolidationError("an elimination entry needs at least two lines")
    debits = sum((line.debit for line in clean), ZERO)
    credits = sum((line.credit for line in clean), ZERO)
    if debits != credits:
        raise ConsolidationError(f"elimination entry does not balance: debits {debits}, credits {credits}")
    entries = {e.entry_id: e for e in load_eliminations(store, group_id)}
    if entry_id is None:
        number = 1 + max((int(i[1:]) for i in entries if i[:1] == "E" and i[1:].isdigit()), default=0)
        entry_id = f"E{number:04d}"
    entry = EliminationEntry(entry_id, entry_date, description.strip(), tuple(clean), group.reporting_currency,
                             created_by, now_utc(now))
    entries[entry_id] = entry
    _save(store, group_id, entries.values(), "add")
    return entry


def delete_elimination(store: SnapshotStore, group_id: str, entry_id: str) -> bool:
    entries = {e.entry_id: e for e in load_eliminations(store, group_id)}
    if entries.pop(entry_id, None) is None:
        return False
    _save(store, group_id, entries.values(), "delete")
    return True
