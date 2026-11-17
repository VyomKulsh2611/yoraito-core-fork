"""Trial balance, P&L and balance sheet by month, and AR/AP aging, computed
from ledger opening balances plus the stored general ledger.

As for Zoho: balance-sheet ledgers are cumulative, income and expense ledgers
run from the start of the financial year, and earlier years' profit is shown
as retained earnings ("Retained Earnings (earlier years' profit)"), because
Tally carries profit forward without journal entries.

Tally specifics:

* Opening balances are a field of each ledger, as of the books' beginning, not
  vouchers. They are added as postings dated the day before the books begin.
* Stock: with accounts integrated with inventory, Tally values stock from its
  stock items, not from ledgers or vouchers (ledgers-and-groups-in-tallyprime).
  The connector asks TallyPrime for those values: the opening stock counts with
  the opening balances, and each month's change goes into the general ledger
  (:func:`stock_ledger_rows`) between a "Closing Stock" asset under Current
  Assets and a "Change in Stock" line in cost of goods sold, so the ledger adds
  up to the trial balance. On a real company (17 Nov 2026) that made the profit
  for each year equal TallyPrime's to the rupee; without it, profit was before
  the change in stock and the balance sheet had no stock.
* Tally lets the opening balances differ (it shows "Difference in opening
  balances"). The opening stock counts with them; what is left gets its own
  row so the trial balance balances.
* Aging: Tally's bill-wise outstanding reports (Bills Receivable, Bills
  Payable) are named in the documentation but their XML layout is not, and
  rebuilding bills from voucher bill allocations needs every voucher since the
  books began on every sync. So aging is from each Sundry Debtor's and
  Sundry Creditor's ledger balance: the balance is matched to the most recent
  invoices (first in, first out) and aged by their dates, as if due on the
  invoice date.
"""

from __future__ import annotations

from calendar import monthrange
from collections import OrderedDict, defaultdict
from collections.abc import Iterable
from datetime import date, timedelta
from decimal import Decimal

from .masters import BS_ORDER, PROFIT_AND_LOSS, ZERO, Account

RETAINED_ID = "retained-earnings"
RETAINED_NAME = "Retained Earnings (earlier years' profit)"
OPENING_DIFFERENCE_ID = "opening-difference"
OPENING_DIFFERENCE_NAME = "Difference in opening balances"
CLOSING_STOCK_ID = "closing-stock"
CLOSING_STOCK_NAME = "Closing Stock"
STOCK_CHANGE_ID = "change-in-stock"
STOCK_CHANGE_NAME = "Change in Stock"

Posting = tuple[str, date, Decimal]  # (account id, date, debit - credit)


def month_end(day: date) -> date:
    return day.replace(day=monthrange(day.year, day.month)[1])


def month_starts(start: date, end: date) -> list[date]:
    out, current = [], start.replace(day=1)
    while current <= end:
        out.append(current)
        current = date(current.year + current.month // 12, current.month % 12 + 1, 1)
    return out


def fiscal_year_start(as_of: date, start_month: int) -> date:
    year = as_of.year if as_of.month >= start_month else as_of.year - 1
    return date(year, start_month, 1)


def opening_date(books_from: date | None) -> date:
    """Where opening balances sit: the day before the books begin."""
    return (books_from or date(1900, 1, 2)) - timedelta(days=1)


def opening_postings(accounts: dict[str, Account], books_from: date | None,
                     stock_opening: Decimal = ZERO) -> tuple[list[Posting], Account | None]:
    """Ledger opening balances (and the opening stock, debit-positive) as postings
    the day before the books begin, plus the balancing "Difference in opening
    balances" account when they do not net to zero."""
    day = opening_date(books_from)
    postings = [(a.id, day, a.opening) for a in accounts.values() if a.opening]
    if stock_opening:
        postings.append((CLOSING_STOCK_ID, day, stock_opening))
    difference = -sum((net for _, _, net in postings), ZERO)
    if not difference:
        return postings, None
    side = "Asset" if difference > 0 else "Liability"
    account = Account(id=OPENING_DIFFERENCE_ID, name=OPENING_DIFFERENCE_NAME, parent="", primary=OPENING_DIFFERENCE_NAME,
                      classification=side)
    return postings + [(OPENING_DIFFERENCE_ID, day, difference)], account


def stock_accounts() -> dict[str, Account]:
    """The two accounts stock postings use (see :func:`stock_postings`)."""
    return {
        CLOSING_STOCK_ID: Account(id=CLOSING_STOCK_ID, name=CLOSING_STOCK_NAME, parent="Stock-in-Hand",
                                  primary="Current Assets", classification="Asset", nearest="Stock-in-Hand",
                                  is_stock=True),
        STOCK_CHANGE_ID: Account(id=STOCK_CHANGE_ID, name=STOCK_CHANGE_NAME, parent="", primary=STOCK_CHANGE_NAME,
                                 classification="Expense", pnl_section="Cost of Goods Sold"),
    }


def stock_ledger_rows(tenant_id: str, company_name: str, currency: str, day: date, change: Decimal,
                      month: date) -> list[dict]:
    """``general_ledger`` rows for a month's change in stock (debit-positive), dated ``day``
    (the month's end, or the last day pulled): Closing Stock against Change in Stock."""
    if not change:
        return []
    accounts = stock_accounts()
    transaction_id = f"stock-valuation:{month:%Y-%m}"
    rows = []
    for index, (account_id, net) in enumerate(((CLOSING_STOCK_ID, change), (STOCK_CHANGE_ID, -change)), start=1):
        account = accounts[account_id]
        debit, credit = (net, ZERO) if net > 0 else (ZERO, -net)
        rows.append({
            "tenant_id": tenant_id, "source_system": "tally", "transaction_id": transaction_id,
            "transaction_type": "Stock Valuation", "line_item_id": f"{transaction_id}:{index}",
            "transaction_date": day, "posting_date": None, "doc_number": None,
            "account_id": account_id, "account_code": None, "account_name": account.name,
            "account_type": account.primary, "account_sub_type": account.nearest,
            "account_classification": account.classification,
            "debit": debit, "credit": credit, "amount": debit - credit,
            "currency": currency, "transaction_currency": currency, "exchange_rate": None,
            "entity_name": company_name, "contact_type": None, "contact_id": None, "contact_name": None,
            "class_id": None, "class_name": None, "location_id": None, "location_name": None,
            "memo": f"Change in stock for {month:%b %Y}, from TallyPrime's stock item values",
            "is_adjustment": None, "is_deleted": False, "updated_at": None,
            "source_ref": f"tally:computed/stock-valuation?month={month:%Y-%m}#{account_id}",
        })
    return rows


# -- balances --------------------------------------------------------------------------------


def _cls(accounts: dict[str, Account], account_id: str) -> str | None:
    account = accounts.get(account_id)
    return account.classification if account else None


def profit(postings: Iterable[Posting], accounts: dict[str, Account], start: date | None, end: date) -> Decimal:
    """Credit-positive profit of the postings in ``start``..``end``."""
    total = ZERO
    for account_id, day, net in postings:
        if _cls(accounts, account_id) in ("Revenue", "Expense") and (start is None or day >= start) and day <= end:
            total -= net
    return total


def balances(postings: Iterable[Posting], accounts: dict[str, Account], as_of: date,
             fiscal_start: date) -> dict[str, Decimal]:
    """Debit-positive balance per account as of ``as_of``: balance-sheet accounts
    cumulative, income and expense accounts from ``fiscal_start``."""
    out: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for account_id, day, net in postings:
        if day > as_of:
            continue
        if _cls(accounts, account_id) in ("Revenue", "Expense") and day < fiscal_start:
            continue
        out[account_id] += net
    return out


def _sort_key(accounts: dict[str, Account]):
    def key(account_id: str):
        account = accounts.get(account_id)
        return ((account.name if account else account_id).casefold(), account_id)
    return key


def trial_balance_rows(postings: list[Posting], accounts: dict[str, Account], tenant_id: str, as_of: date,
                       fiscal_start_month: int, currency: str) -> list[dict]:
    fy_start = fiscal_year_start(as_of, fiscal_start_month)
    bal = balances(postings, accounts, as_of, fy_start)
    retained = profit(postings, accounts, None, fy_start - timedelta(days=1))
    rows = []
    items = [(a, bal[a]) for a in sorted(bal, key=_sort_key(accounts))] + ([(RETAINED_ID, -retained)] if retained else [])
    for account_id, net in items:
        if net == 0:
            continue
        account = accounts.get(account_id)
        if account_id == RETAINED_ID:
            name, kind, cls = RETAINED_NAME, PROFIT_AND_LOSS, "Equity"
        else:
            name = account.name if account else account_id
            kind = account.primary if account else "Unknown"
            cls = account.classification if account else None
        rows.append({
            "tenant_id": tenant_id, "source_system": "tally", "as_of": as_of, "account_id": account_id,
            "account_code": None, "account_name": name, "account_type": kind, "classification": cls,
            "debit": net if net > 0 else ZERO, "credit": -net if net < 0 else ZERO, "currency": currency,
            "source_ref": f"tally:computed/trial_balance?as_of={as_of.isoformat()}#{account_id}",
        })
    return rows


def closing_balance_mismatches(postings: list[Posting], accounts: dict[str, Account], as_of: date,
                               fiscal_start_month: int) -> list[str]:
    """Balance-sheet ledgers whose computed balance differs from the closing
    balance Tally reported for ``as_of`` (Profit & Loss A/c and stock ledgers aside)."""
    bal = balances(postings, accounts, as_of, fiscal_year_start(as_of, fiscal_start_month))
    out = []
    for account in sorted(accounts.values(), key=lambda a: a.name.casefold()):
        if account.closing is None or account.classification not in ("Asset", "Liability", "Equity") \
                or account.is_profit_and_loss or account.is_stock or account.id == OPENING_DIFFERENCE_ID:
            continue
        computed = bal.get(account.id, ZERO)
        if computed != account.closing:
            out.append(f"{account.name} (Tally {_drcr(account.closing)}, computed {_drcr(computed)})")
    return out


def _drcr(amount: Decimal) -> str:
    return f"{abs(amount):,.2f} {'Dr' if amount >= 0 else 'Cr'}"


# -- report cells ----------------------------------------------------------------------------


class _Cells:
    """Builds ``report_cells`` rows for one report."""

    def __init__(self, tenant_id: str, report_name: str, report_key: str, columns: list[tuple[str, date, date]],
                 start: date | None, end: date, basis: str | None, currency: str) -> None:
        self.args = (tenant_id, report_name, report_key, start, end, basis, currency)
        self.columns = columns
        self.rows: list[dict] = []
        self.index = 0

    def add(self, kind: str, group: str | None, path: tuple[str, ...], label: str, ref: str | None,
            values: list[Decimal | None], texts: list[str] | None = None) -> None:
        tenant_id, report_name, report_key, start, end, basis, currency = self.args
        self.index += 1
        texts = texts or []
        for i, ((title, col_start, col_end), value) in enumerate(zip(self.columns, values), start=1):
            text = texts[i - 1] if i <= len(texts) else None if value is None else f"{value:.2f}"
            self.rows.append({
                "tenant_id": tenant_id, "source_system": "tally", "report_name": report_name,
                "report_key": report_key, "start_date": start, "end_date": end, "basis": basis,
                "currency": currency, "row_index": self.index, "row_kind": kind, "row_group": group,
                "row_path": " > ".join(path) or None, "row_label": label, "row_ref": ref,
                "column_index": i, "column_key": title, "column_title": title,
                "column_start": col_start, "column_end": col_end,
                "value_text": text, "value_amount": value,
                "source_ref": f"tally:computed/{report_name}?key={report_key}#row={self.index}&col={i}",
            })


PNL_SECTIONS = (("Income", 1), ("Cost of Goods Sold", -1), ("Expenses", -1), ("Other Income", 1),
                ("Other Expenses", -1))


def profit_and_loss_cells(postings: list[Posting], accounts: dict[str, Account], tenant_id: str, report_key: str,
                          start: date, end: date, basis: str, currency: str) -> list[dict]:
    """P&L by month with a Total column, laid out like the other connectors'."""
    months = month_starts(start, end)
    columns = [(f"{m:%b %Y}", m, month_end(m)) for m in months] + [("Total", months[0], month_end(months[-1]))]
    per: dict[str, list[Decimal]] = defaultdict(lambda: [ZERO] * len(months))
    for account_id, day, net in postings:
        if _cls(accounts, account_id) not in ("Revenue", "Expense") or not months[0] <= day <= end:
            continue
        per[account_id][(day.year - months[0].year) * 12 + day.month - months[0].month] += net
    cells = _Cells(tenant_id, "ProfitAndLoss", report_key, columns, months[0], month_end(months[-1]), basis, currency)

    def section_of(account_id: str) -> str:
        account = accounts[account_id]
        return account.pnl_section or ("Income" if account.classification == "Revenue" else "Expenses")

    totals: dict[str, list[Decimal]] = {}
    gross = operating = [ZERO] * len(months)
    for title, sign in PNL_SECTIONS:
        ids = sorted((a for a in per if section_of(a) == title), key=_sort_key(accounts))
        section = [ZERO] * len(months)
        for account_id in ids:
            values = [-v if sign > 0 else v for v in per[account_id]]
            section = [s + v for s, v in zip(section, values)]
            cells.add("data", None, (title,), accounts[account_id].name, account_id,
                      [v or None for v in values] + [sum(values, ZERO)])
        totals[title] = section
        if ids:
            cells.add("summary", title.replace(" ", ""), (title,), f"Total {title}", None,
                      section + [sum(section, ZERO)])
        if title == "Cost of Goods Sold":
            gross = [i - c for i, c in zip(totals["Income"], section)]
            cells.add("summary", "GrossProfit", (), "Gross Profit", None, gross + [sum(gross, ZERO)])
        if title == "Expenses":
            operating = [g - e for g, e in zip(gross, section)]
            cells.add("summary", "NetOperatingIncome", (), "Net Operating Income", None,
                      operating + [sum(operating, ZERO)])
    other = [i - e for i, e in zip(totals["Other Income"], totals["Other Expenses"])]
    if any(other):
        cells.add("summary", "NetOtherIncome", (), "Net Other Income", None, other + [sum(other, ZERO)])
    net = [o + x for o, x in zip(operating, other)]
    cells.add("summary", "NetIncome", (), "Net Income", None, net + [sum(net, ZERO)])
    return cells.rows


def _bs_order(name: str) -> tuple:
    return (BS_ORDER.index(name) if name in BS_ORDER else len(BS_ORDER), name.casefold())


def balance_sheet_cells(postings: list[Posting], accounts: dict[str, Account], tenant_id: str, report_key: str,
                        start: date, end: date, fiscal_start_month: int, basis: str, currency: str) -> list[dict]:
    """Balance sheet at each month end, sub-sections by Tally's primary groups."""
    months = month_starts(start, end)
    columns = [(f"{m:%b %Y}", m, month_end(m)) for m in months]
    by_col: list[dict[str, Decimal]] = []
    retained, net_income = [], []
    for m in months:
        as_of = min(month_end(m), end)
        fy_start = fiscal_year_start(as_of, fiscal_start_month)
        bal = balances(postings, accounts, as_of, fy_start)
        by_col.append({a: v for a, v in bal.items() if accounts.get(a) and accounts[a].bs_path})
        retained.append(profit(postings, accounts, None, fy_start - timedelta(days=1)))
        net_income.append(profit(postings, accounts, fy_start, as_of))
    ids = {a for col in by_col for a in col}
    cells = _Cells(tenant_id, "BalanceSheet", report_key, columns, months[0], end, basis, currency)

    def section_rows(path: tuple[str, ...], sign: int) -> list[Decimal]:
        section = [ZERO] * len(months)
        for account_id in sorted((a for a in ids if accounts[a].bs_path == path), key=_sort_key(accounts)):
            values = [sign * col.get(account_id, ZERO) for col in by_col]
            if any(values):
                section = [s + v for s, v in zip(section, values)]
                cells.add("data", None, path, accounts[account_id].name, account_id, values)
        return section

    def total(path: tuple[str, ...], label: str, values: list[Decimal]) -> None:
        cells.add("summary", label.replace(" ", "").replace("-", ""), path, label, None, values)

    def subsections(cls: str) -> list[str]:
        return sorted({accounts[a].primary for a in ids if accounts[a].classification == cls}, key=_bs_order)

    assets = [ZERO] * len(months)
    for sub in subsections("Asset"):
        part = section_rows(("Assets", sub), 1)
        if any(part):
            total(("Assets", sub), f"Total {sub}", part)
        assets = [a + p for a, p in zip(assets, part)]
    total(("Assets",), "Total Assets", assets)
    liabilities = [ZERO] * len(months)
    for sub in subsections("Liability"):
        part = section_rows(("Liabilities and Equity", "Liabilities", sub), -1)
        if any(part):
            total(("Liabilities and Equity", "Liabilities", sub), f"Total {sub}", part)
        liabilities = [a + p for a, p in zip(liabilities, part)]
    total(("Liabilities and Equity", "Liabilities"), "Total Liabilities", liabilities)
    equity = section_rows(("Liabilities and Equity", "Equity"), -1)
    cells.add("data", None, ("Liabilities and Equity", "Equity"), "Retained Earnings", RETAINED_ID, retained)
    cells.add("data", None, ("Liabilities and Equity", "Equity"), "Net Income", None, net_income)
    equity = [e + r + n for e, r, n in zip(equity, retained, net_income)]
    total(("Liabilities and Equity", "Equity"), "Total Equity", equity)
    total(("Liabilities and Equity",), "Total Liabilities and Equity", [li + e for li, e in zip(liabilities, equity)])
    return cells.rows


# -- aging -------------------------------------------------------------------------------------

AGING_BUCKETS = ("Current", "1 - 30", "31 - 60", "61 - 90", "91 and over")


def _bucket(days: int) -> int:
    return 0 if days <= 0 else 1 if days <= 30 else 2 if days <= 60 else 3 if days <= 90 else 4


def open_items(account: Account, entries: list[dict], as_of: date, receivable: bool) -> list[dict]:
    """A party's open items, first in first out: its balance is matched to the
    most recent postings that increased it. ``entries`` are dicts with ``date``,
    ``net`` (debit-positive), ``type``, ``number`` and ``id``."""
    sign = 1 if receivable else -1
    entries = sorted((e for e in entries if e["date"] <= as_of), key=lambda e: (e["date"], e["id"]))
    balance = sum((sign * e["net"] for e in entries), ZERO)
    if balance == 0 or not entries:
        return []

    def item(entry: dict, total: Decimal, open_amount: Decimal) -> dict:
        days = (as_of - entry["date"]).days
        return {"_id": entry["id"], "_party": account.name, "_party_id": account.id, "_date": entry["date"],
                "_type": entry["type"], "_number": entry["number"], "_total": total, "_balance": open_amount,
                "_days": days, "_bucket": _bucket(days)}

    if balance < 0:  # an advance or overpayment: one unapplied credit, shown as current
        latest = entries[-1]
        return [{**item(latest, balance, balance), "_days": 0, "_bucket": 0, "_type": "Unapplied balance"}]
    out, remaining = [], balance
    for entry in reversed(entries):
        amount = sign * entry["net"]
        if amount <= 0:
            continue
        take = min(amount, remaining)
        out.append(item(entry, amount, take))
        remaining -= take
        if remaining == 0:
            break
    return out


def aging_summary_cells(items: list[dict], tenant_id: str, report_name: str, report_key: str, as_of: date,
                        currency: str) -> list[dict]:
    totals: OrderedDict[str, dict] = OrderedDict()
    for item in items:
        entry = totals.setdefault(item["_party_id"], {"name": item["_party"], "buckets": [ZERO] * 5})
        entry["buckets"][item["_bucket"]] += item["_balance"]
    columns = [(t, None, None) for t in AGING_BUCKETS + ("Total",)]
    cells = _Cells(tenant_id, report_name, report_key, columns, None, as_of, None, currency)
    grand = [ZERO] * 6
    for ref, entry in sorted(totals.items(), key=lambda kv: kv[1]["name"].casefold()):
        values = entry["buckets"] + [sum(entry["buckets"], ZERO)]
        grand = [g + v for g, v in zip(grand, values)]
        cells.add("data", None, (), entry["name"], ref, [v or None for v in values])
    cells.add("summary", "GrandTotal", (), "TOTAL", None, grand)
    return cells.rows


def aging_detail_cells(items: list[dict], tenant_id: str, report_name: str, report_key: str, as_of: date,
                       currency: str) -> list[dict]:
    titles = ("Date", "Transaction Type", "Num", "Name", "Due Date", "Past Due", "Amount", "Open Balance")
    columns = [(t, None, None) for t in titles]
    cells = _Cells(tenant_id, report_name, report_key, columns, None, as_of, None, currency)
    section_titles = ("Current", "1 - 30 days past due", "31 - 60 days past due", "61 - 90 days past due",
                      "91 or more days past due")
    for bucket, title in enumerate(section_titles):
        docs = sorted((i for i in items if i["_bucket"] == bucket), key=lambda i: (i["_date"], i["_id"]))
        for item in docs:
            texts = [item["_date"].isoformat(), item["_type"], item["_number"] or "", item["_party"],
                     item["_date"].isoformat(), str(max(item["_days"], 0))]
            cells.add("data", None, (title,), item["_party"], item["_id"],
                      [None] * 6 + [item["_total"], item["_balance"]], texts)
        if docs:
            cells.add("summary", None, (title,), f"Total for {title}", None,
                      [None] * 6 + [sum((i["_total"] for i in docs), ZERO), sum((i["_balance"] for i in docs), ZERO)])
    cells.add("summary", "GrandTotal", (), "TOTAL", None,
              [None] * 6 + [sum((i["_total"] for i in items), ZERO), sum((i["_balance"] for i in items), ZERO)])
    return cells.rows
