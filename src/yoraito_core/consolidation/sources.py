"""Reading the member companies' synced data.

Everything here reads the normalized tables the connectors write, so it works
the same for QuickBooks, Xero, Zoho and any later connector.

* :func:`source_accounts`: a member's accounts, from its chart of accounts
  (``master_data``, entity ``Account``) plus any account its trial balance
  carries that the chart lacks (Zoho's computed retained-earnings row).
  Inactive accounts are left out unless a trial balance still shows them.
* :func:`member_trial_balance`: the newest trial balance snapshot whose
  ``as_of`` is the date asked, on the basis asked. A trial balance for another
  date is never used in its place.
* :func:`month_activity`: one month's movement per account for the monthly
  P&L. The general ledger month (partition ``<basis>.<YYYY-MM>``) is used
  when it was pulled, because it is exact. Otherwise the month's column of
  the member's own ``ProfitAndLoss`` report (the newest one with that whole
  month as a column), which every connector pulls, including Xero below the
  Advanced tier where the ledger is not available. P&L report amounts are
  shown income-positive and expense-positive; they are turned back into
  debit-positive movements by the account's classification.
"""

from __future__ import annotations

import json
from calendar import monthrange
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from ..storage import SnapshotInfo, SnapshotStore
from .errors import MissingDataError

ZERO = Decimal(0)

_CLASSIFICATION_WORDS = {"asset": "Asset", "liability": "Liability", "equity": "Equity", "revenue": "Revenue",
                         "income": "Revenue", "expense": "Expense"}


def normalize_classification(value: object) -> str | None:
    """"Asset" (QuickBooks), "ASSET" (Xero) and the like to the normalized names."""
    return _CLASSIFICATION_WORDS.get(str(value or "").strip().lower())


@dataclass(frozen=True)
class SourceAccount:
    tenant_id: str
    source_system: str
    account_id: str
    account_code: str | None
    account_name: str
    account_type: str | None
    classification: str | None
    active: bool | None = None

    @property
    def key(self) -> tuple[str, str]:
        return (self.tenant_id, self.account_id)


def _first(record: dict, *keys: str):
    for key in keys:
        value = record.get(key)
        if value not in (None, ""):
            return value
    return None


def _from_trial_balance(row: dict) -> SourceAccount:
    return SourceAccount(row["tenant_id"], row["source_system"], row["account_id"], row["account_code"],
                         row["account_name"], row["account_type"], normalize_classification(row["classification"]))


def source_accounts(store: SnapshotStore, tenant_id: str, as_of: date | None = None,
                    basis: str = "Accrual") -> list[SourceAccount]:
    """A member's accounts (see the module notes), sorted by code then name."""
    accounts: dict[str, SourceAccount] = {}
    try:
        _, master = store.read(tenant_id, "master_data", partition="Account")
        master_rows = master.to_pylist()
    except KeyError:
        master_rows = []
    for row in master_rows:
        if row["entity_type"] != "Account" or not row["entity_id"]:
            continue
        record = json.loads(row["record_json"] or "{}")
        accounts[row["entity_id"]] = SourceAccount(
            tenant_id, row["source_system"], row["entity_id"], row["code"] or _first(record, "AcctNum", "Code",
                                                                                     "account_code"),
            row["fully_qualified_name"] or row["name"] or row["entity_id"],
            _first(record, "AccountType", "Type", "account_type"),
            normalize_classification(_first(record, "Classification", "Class", "classification")),
            row["active"])
    seen_in_tb: set[str] = set()
    tb_rows = latest_trial_balance(store, tenant_id)
    if as_of is not None:
        try:
            tb_rows = tb_rows + member_trial_balance(store, tenant_id, as_of, basis)[1]
        except MissingDataError:
            pass
    for row in tb_rows:
        seen_in_tb.add(row["account_id"])
        found = accounts.get(row["account_id"])
        tb = _from_trial_balance(row)
        if found is None:
            accounts[row["account_id"]] = tb
        else:
            accounts[row["account_id"]] = SourceAccount(
                found.tenant_id, found.source_system, found.account_id, found.account_code or tb.account_code,
                found.account_name, found.account_type or tb.account_type, found.classification or tb.classification,
                found.active)
    kept = [a for a in accounts.values() if a.active is not False or a.account_id in seen_in_tb]
    return sorted(kept, key=lambda a: (a.account_code or "", a.account_name.lower(), a.account_id))


# -- trial balances ---------------------------------------------------------------------------------


def latest_trial_balance(store: SnapshotStore, tenant_id: str) -> list[dict]:
    try:
        _, table = store.read(tenant_id, "trial_balance")
    except KeyError:
        return []
    return table.to_pylist()


def member_trial_balance(store: SnapshotStore, tenant_id: str, as_of: date,
                         basis: str = "Accrual") -> tuple[SnapshotInfo, list[dict]]:
    """The newest trial balance snapshot as of ``as_of`` on ``basis``."""
    for info in reversed(store.snapshots(tenant_id, "trial_balance")):
        if info.params.get("as_of") != as_of.isoformat():
            continue
        if info.params.get("accounting_method", basis) != basis:
            continue
        _, table = store.read(tenant_id, "trial_balance", snapshot_id=info.snapshot_id)
        return info, table.to_pylist()
    raise MissingDataError(f"{tenant_id} has no {basis} trial balance as of {as_of.isoformat()}; pull one first")


def net(row: dict) -> Decimal:
    return (row["debit"] or ZERO) - (row["credit"] or ZERO)


# -- monthly movement ---------------------------------------------------------------------------------


def month_end(day: date) -> date:
    return day.replace(day=monthrange(day.year, day.month)[1])


@dataclass
class MonthActivity:
    """Debit-positive movement per account in one month of one member."""
    tenant_id: str
    month: date
    source: str  # "general_ledger" or "report_cells"
    snapshot_ids: list[str]
    currency: str | None
    amounts: dict[str, Decimal] = field(default_factory=dict)
    accounts: dict[str, SourceAccount] = field(default_factory=dict)  # what the rows say about each account
    refs: dict[str, str] = field(default_factory=dict)


def _single_currency(values, tenant_id: str, what: str) -> str | None:
    found = {v for v in values if v}
    if len(found) > 1:
        raise MissingDataError(f"{tenant_id} {what} mixes currencies {sorted(found)}")
    return found.pop() if found else None


def _from_ledger(store: SnapshotStore, tenant_id: str, month: date, basis: str,
                 accounts: dict[str, SourceAccount]) -> MonthActivity | None:
    info = store.latest(tenant_id, "general_ledger", f"{basis}.{month:%Y-%m}")
    if info is None:
        return None
    _, table = store.read(tenant_id, "general_ledger", snapshot_id=info.snapshot_id)
    rows = [r for r in table.to_pylist() if not r["is_deleted"]]
    activity = MonthActivity(tenant_id, month, "general_ledger", [info.snapshot_id],
                             _single_currency((r["currency"] for r in rows), tenant_id, f"ledger {month:%Y-%m}"))
    amounts: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for r in rows:
        amounts[r["account_id"]] += r["amount"]
        known = accounts.get(r["account_id"])
        activity.accounts.setdefault(r["account_id"], SourceAccount(
            tenant_id, r["source_system"], r["account_id"], r["account_code"], r["account_name"], r["account_type"],
            normalize_classification(r["account_classification"]) or (known.classification if known else None)))
        activity.refs.setdefault(r["account_id"], f"{tenant_id}:general_ledger/{info.snapshot_id}"
                                                  f"#{r['account_id']}")
    activity.amounts = dict(amounts)
    return activity


def _report_sign_class(row: dict, known: SourceAccount | None) -> str:
    if known is not None and known.classification in ("Revenue", "Expense"):
        return known.classification
    path = (row["row_path"] or "").lower()
    return "Revenue" if ("income" in path or "revenue" in path) and "expense" not in path else "Expense"


def _from_report(store: SnapshotStore, tenant_id: str, month: date, basis: str,
                 accounts: dict[str, SourceAccount]) -> MonthActivity | None:
    candidates = [i for i in store.current(tenant_id, "report_cells")
                  if i.params.get("report") == "ProfitAndLoss" and i.params.get("accounting_method", basis) == basis]
    for info in sorted(candidates, key=lambda i: i.created_at, reverse=True):
        _, table = store.read(tenant_id, "report_cells", snapshot_id=info.snapshot_id)
        cells = [r for r in table.to_pylist() if r["column_start"] == month and r["column_end"] == month_end(month)]
        if not cells:
            continue
        column = min(r["column_index"] for r in cells)  # a one-month report repeats the month as its Total
        cells = [r for r in cells if r["column_index"] == column]
        activity = MonthActivity(tenant_id, month, "report_cells", [info.snapshot_id],
                                 _single_currency((r["currency"] for r in cells), tenant_id,
                                                  f"P&L {month:%Y-%m}"))
        amounts: dict[str, Decimal] = defaultdict(lambda: ZERO)
        for r in cells:
            if r["row_kind"] != "data" or not r["row_ref"] or r["value_amount"] is None:
                continue
            known = accounts.get(r["row_ref"])
            cls = _report_sign_class(r, known)
            amounts[r["row_ref"]] += -r["value_amount"] if cls == "Revenue" else r["value_amount"]
            activity.accounts.setdefault(r["row_ref"], known or SourceAccount(
                tenant_id, r["source_system"], r["row_ref"], None, r["row_label"] or r["row_ref"], None, cls))
            activity.refs.setdefault(r["row_ref"], r["source_ref"])
        activity.amounts = dict(amounts)
        return activity
    return None


def month_activity(store: SnapshotStore, tenant_id: str, month: date, basis: str = "Accrual",
                   accounts: dict[str, SourceAccount] | None = None) -> MonthActivity:
    """One month's movement per account (see the module notes for the sources)."""
    month = month.replace(day=1)
    found = _from_ledger(store, tenant_id, month, basis, accounts or {})
    if found is None:
        found = _from_report(store, tenant_id, month, basis, accounts or {})
    if found is None:
        raise MissingDataError(f"{tenant_id} has neither a general ledger nor a monthly {basis} P&L for "
                               f"{month:%Y-%m}; sync that month first")
    return found
