"""Consolidated P&L and balance sheet as ``report_cells``, and storing a consolidation.

Rows follow the layout the connectors produce (the Zoho connector's computed
reports, which copy QuickBooks'): P&L sections Income, Cost of Goods Sold,
Expenses, Other Income, Other Expenses with "Total ..." summary rows, Gross
Profit, Net Operating Income, Net Other Income and Net Income; balance sheet
paths "Assets > Current Assets", "Liabilities and Equity > Liabilities >
Current Liabilities" and so on, with Net Income for the year in equity. Data
rows are standard accounts: ``row_label`` is the standard name and ``row_ref``
the standard code. Amounts are shown the way the reports show them: income,
liabilities and equity credit-positive, assets and expenses debit-positive.

Columns:

* P&L: one column per month (``column_key`` ``YYYY-MM``; members plus that
  month's eliminations), then the whole period per member (``column_key`` the
  member's tenant id), ``Eliminations`` and ``Total``. Each month column adds
  up to the Total, and so do the member columns plus Eliminations.
* Balance sheet: one column per member, ``Eliminations``, ``Total``, all as of
  the date.

The reports are stored in the group tenant with ``report_name``
"ProfitAndLoss" and "BalanceSheet" and ``source_system`` "consolidation", so
anything that shows a company's reports shows the group's the same way.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from ..connectors.quickbooks.pull import report_key
from ..ledger import to_table
from ..storage import SnapshotStore
from .chart import PROFIT_AND_LOSS, SECTION, SECTIONS
from .consolidate import (
    ConsolidatedProfitAndLoss,
    ConsolidatedTrialBalance,
    consolidated_profit_and_loss,
    consolidated_trial_balance,
)
from .group import write_rows
from .sources import month_end

ZERO = Decimal(0)


class _Cells:
    def __init__(self, group_id: str, report_name: str, key: str, columns: list[tuple[str, str, date | None, date]],
                 start: date | None, end: date, basis: str, currency: str) -> None:
        self.meta = (group_id, report_name, key, start, end, basis, currency)
        self.columns = columns
        self.rows: list[dict] = []
        self.index = 0

    def add(self, kind: str, group: str | None, path: tuple[str, ...], label: str, ref: str | None,
            values: list[Decimal | None]) -> None:
        group_id, report_name, key, start, end, basis, currency = self.meta
        self.index += 1
        for i, ((title, column_key, col_start, col_end), value) in enumerate(zip(self.columns, values), start=1):
            self.rows.append({
                "tenant_id": group_id, "source_system": "consolidation", "report_name": report_name,
                "report_key": key, "start_date": start, "end_date": end, "basis": basis, "currency": currency,
                "row_index": self.index, "row_kind": kind, "row_group": group,
                "row_path": " > ".join(path) or None, "row_label": label, "row_ref": ref,
                "column_index": i, "column_key": column_key, "column_title": title,
                "column_start": col_start, "column_end": col_end,
                "value_text": None if value is None else f"{value:.2f}", "value_amount": value,
                "source_ref": f"consolidation:{group_id}/{report_name}?key={key}#row={self.index}&col={i}",
            })


def _add(a: list[Decimal], b: list[Decimal]) -> list[Decimal]:
    return [x + y for x, y in zip(a, b)]


def _blank_zeros(values: list[Decimal]) -> list[Decimal | None]:
    """Data rows leave zero cells blank except the last (Total) column, as the connectors do."""
    return [v or None for v in values[:-1]] + values[-1:]


def profit_and_loss_report_key(start: date, end: date, basis: str) -> str:
    return report_key("ProfitAndLoss", start_date=start.isoformat(), end_date=end.isoformat(),
                      summarize_column_by="Month", accounting_method=basis)


def balance_sheet_report_key(as_of: date, basis: str) -> str:
    return report_key("BalanceSheet", report_date=as_of.isoformat(), accounting_method=basis)


def profit_and_loss_cells(pnl: ConsolidatedProfitAndLoss, key: str | None = None) -> list[dict]:
    key = key or profit_and_loss_report_key(pnl.start, pnl.end, pnl.basis)
    columns = ([(f"{m:%b %Y}", f"{m:%Y-%m}", m, month_end(m)) for m in pnl.months]
               + [(m.label, m.tenant_id, pnl.start, pnl.end) for m in pnl.members]
               + [("Eliminations", "eliminations", pnl.start, pnl.end), ("Total", "total", pnl.start, pnl.end)])
    cells = _Cells(pnl.group_id, "ProfitAndLoss", key, columns, pnl.start, pnl.end, pnl.basis, pnl.currency)
    width = len(columns)

    def values(code: str) -> list[Decimal]:
        """Debit-positive: months, members, eliminations, total."""
        members = pnl.by_member.get(code, {})
        return (list(pnl.by_month.get(code, [ZERO] * len(pnl.months)))
                + [members.get(m.tenant_id, ZERO) for m in pnl.members]
                + [pnl.eliminations.get(code, ZERO), pnl.total(code)])

    totals: dict[str, list[Decimal]] = {}
    for section in (s for s in SECTIONS if s.statement == PROFIT_AND_LOSS):
        accounts = sorted((a for a in pnl.accounts.values() if a.section == section.key), key=lambda a: a.code)
        total = [ZERO] * width
        for account in accounts:
            shown = [v * section.sign for v in values(account.code)]
            if not any(shown):
                continue
            total = _add(total, shown)
            cells.add("data", None, section.path, account.name, account.code, _blank_zeros(shown))
        totals[section.key] = total
        if any(total):
            cells.add("summary", section.title.replace(" ", ""), section.path, f"Total {section.title}", None, total)
        if section.key == "cogs":
            gross = [i - c for i, c in zip(totals["revenue"], total)]
            cells.add("summary", "GrossProfit", (), "Gross Profit", None, gross)
        if section.key == "operating_expenses":
            operating = [g - e for g, e in zip(gross, total)]
            cells.add("summary", "NetOperatingIncome", (), "Net Operating Income", None, operating)
    other = [i - e for i, e in zip(totals["other_income"], totals["other_expenses"])]
    if any(other):
        cells.add("summary", "NetOtherIncome", (), "Net Other Income", None, other)
    cells.add("summary", "NetIncome", (), "Net Income", None, _add(operating, other))
    return cells.rows


def balance_sheet_cells(tb: ConsolidatedTrialBalance, key: str | None = None) -> list[dict]:
    key = key or balance_sheet_report_key(tb.as_of, tb.basis)
    members = [m.member for m in tb.members]
    columns = ([(m.label, m.tenant_id, None, tb.as_of) for m in members]
               + [("Eliminations", "eliminations", None, tb.as_of), ("Total", "total", None, tb.as_of)])
    cells = _Cells(tb.group_id, "BalanceSheet", key, columns, None, tb.as_of, tb.basis, tb.currency)
    width = len(columns)

    def values(line) -> list[Decimal]:
        return [line.by_member.get(m.tenant_id, ZERO) for m in members] + [line.eliminations, line.amount]

    net_income = [ZERO] * width  # credit-positive profit of the fiscal year to date
    for line in tb.lines:
        if line.account.statement == PROFIT_AND_LOSS:
            net_income = [n - v for n, v in zip(net_income, values(line))]

    def section_rows(section_key: str) -> list[Decimal]:
        section = SECTION[section_key]
        part = [ZERO] * width
        for line in tb.lines:
            if line.account.section != section_key:
                continue
            shown = [v * section.sign for v in values(line)]
            if any(shown):
                part = _add(part, shown)
                cells.add("data", None, section.path, line.account.name, line.code, shown)
        return part

    def total(path: tuple[str, ...], label: str, amounts: list[Decimal]) -> None:
        cells.add("summary", label.replace(" ", "").replace("-", ""), path, label, None, amounts)

    assets = [ZERO] * width
    for section_key in ("current_assets", "fixed_assets", "other_assets"):
        part = section_rows(section_key)
        if any(part):
            total(SECTION[section_key].path, f"Total {SECTION[section_key].title}", part)
        assets = _add(assets, part)
    total(("Assets",), "Total Assets", assets)
    liabilities = [ZERO] * width
    for section_key in ("current_liabilities", "long_term_liabilities"):
        part = section_rows(section_key)
        if any(part):
            total(SECTION[section_key].path, f"Total {SECTION[section_key].title}", part)
        liabilities = _add(liabilities, part)
    total(SECTION["current_liabilities"].path[:2], "Total Liabilities", liabilities)
    equity = section_rows("equity")
    cells.add("data", None, SECTION["equity"].path, "Net Income", None, net_income)
    equity = _add(equity, net_income)
    total(SECTION["equity"].path, "Total Equity", equity)
    total(SECTION["equity"].path[:1], "Total Liabilities and Equity", _add(liabilities, equity))
    return cells.rows


def write_consolidation(store: SnapshotStore, group_id: str, start: date, end: date, basis: str = "Accrual",
                        include_suggested: bool = False) -> dict:
    """Consolidate whole months ``start``..``end`` and store the results in the
    group tenant: the trial balance as of ``end`` (``trial_balance``), what each
    line is made of (``consolidation_detail``), the P&L by month and the balance
    sheet as of ``end`` (``report_cells``). Returns ``(SnapshotInfo, created)``
    per dataset, like the connectors' pulls, and the computed
    ``consolidated_trial_balance`` and ``consolidated_profit_and_loss``."""
    tb = consolidated_trial_balance(store, group_id, end, basis, include_suggested)
    pnl = consolidated_profit_and_loss(store, group_id, start, end, basis, include_suggested)
    params = {"as_of": end.isoformat(), "accounting_method": basis, "members": tb.snapshots,
              "include_suggested": include_suggested}
    pnl_key = profit_and_loss_report_key(start, end, basis)
    bs_key = balance_sheet_report_key(end, basis)
    pnl_params = {"report": "ProfitAndLoss", "start_date": start.isoformat(), "end_date": end.isoformat(),
                  "summarize_column_by": "Month", "accounting_method": basis,
                  "sources": {f"{t}/{m}": s for (t, m), s in sorted(pnl.sources.items())},
                  "include_suggested": include_suggested}
    bs_params = {"report": "BalanceSheet", "report_date": end.isoformat(), "accounting_method": basis,
                 "members": tb.snapshots, "include_suggested": include_suggested}
    return {
        "consolidated_trial_balance": tb,
        "consolidated_profit_and_loss": pnl,
        "trial_balance": write_rows(store, group_id, "trial_balance", tb.trial_balance_rows(), params),
        "consolidation_detail": write_rows(store, group_id, "consolidation_detail", tb.detail_rows(), params),
        "reports": {
            "ProfitAndLoss": store.write(group_id, "report_cells", to_table("report_cells", profit_and_loss_cells(
                pnl, pnl_key)), pnl_params, partition=pnl_key),
            "BalanceSheet": store.write(group_id, "report_cells", to_table("report_cells", balance_sheet_cells(
                tb, bs_key)), bs_params, partition=bs_key),
        },
    }
