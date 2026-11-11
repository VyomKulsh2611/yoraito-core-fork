"""Sage Accounting data into the normalized tables.

Where the numbers come from (Sage's v3.1 Swagger file,
developer.sage.com/accounting/files/swagger.full.json, read from the Wayback
Machine copy of 11 Nov 2025; checked 11 Nov 2026):

* ``GET /ledger_entries``: every posted debit or credit, with ``date``,
  ``debit``, ``credit``, ``ledger_account``, ``transaction``, ``contact``,
  ``description`` and a ``deleted`` flag. Filters: ``from_date``, ``to_date``,
  ``transaction_id``, ``ledger_account_id``, ``updated_or_created_since``.
  Available in all six v3.1 countries. Amounts are taken to be in the
  business's base currency (the Swagger file does not say; a transaction's
  ``total`` is documented as base currency). A negative debit or credit is
  booked to the other side so both columns stay positive and ``amount`` is
  unchanged.
* ``GET /transactions``: the transaction behind each entry, for its type
  (``transaction_type.id``: ``SALES_INVOICE``, ``JOURNAL``, ``CORRECTION``, ...),
  reference and ``deleted`` flag. The transactions guide says the list
  includes corrected and deleted transactions, so entries of a deleted
  transaction are left out as well as deleted entries.
* Ledger accounts: ``ledger_account_group`` (``{"id": "ASSET", "displayed_as":
  "Asset"}`` in the journals guide), ``ledger_account_type`` (``SALES`` and
  ``FIXED_ASSETS`` in the journals guide) and ``ledger_account_classification``
  (a finer, regional grouping; kept in master data only).
* The trial balance, P&L by month and balance sheet by month are computed from
  that ledger, as for Zoho. Sage documents ``GET /trial_balance`` (from_date,
  to_date; per account ``opening_balance``, ``debit``, ``credit``,
  ``closing_balance``) for the UK, Ireland and Canada only, and only in the
  Reporting section of its reference, which was not archived; the shape here
  comes from a community copy of Sage's OpenAPI file
  (github.com/chrisjohnleah/sage-business-cloud-accounting-api,
  resources/openapi/sage-accounting-3.1.0.json). Where it answers, it is
  stored as ``SageTrialBalance`` and used to tie out the computed ledger.
* AR and AP aging from ``GET /sales_invoices`` and ``GET /purchase_invoices``
  (``outstanding_amount``, ``base_currency_outstanding_amount``, ``due_date``,
  ``status``). Statuses from guides/concepts/artefact_statuses: DRAFT and
  PRO-FORMA do not affect ledger balances; VOID sales invoices stay listed;
  PAID, UNPAID, PART_PAID (spelled PARTPAID in the guide, PART_PAID in the
  reference's examples), DISPUTED.

**Classification.** Sage's docs show only a few ``ledger_account_type`` ids
(SALES, FIXED_ASSETS) and one group id (ASSET). The full type list used below
(SALES, OTHER_INCOME, DIRECT_EXPENSES, OVERHEADS, DEPRECIATION,
CURRENT_ASSETS, FIXED_ASSETS, FUTURE_ASSETS, BANK, CURRENT_LIABILITY,
FUTURE_LIABILITY, EQUITY, LINE_OF_CREDIT) is from CData's Sage driver
reference (cdn.cdata.com/help/GAN/odbc/pg_table-ledgeraccounts.htm), a third
party; its list prints EQUITY's slot as "v". So the account's group decides
first when its id or name names one of the five classes, then the type list,
then the words in the type.

**Year ends.** ``financial_settings.year_end_date`` can fall mid-month (the
reference's example is 15 Dec), so financial years run from the day after one
anniversary of it to the next, not by calendar month.
"""

from __future__ import annotations

from calendar import monthrange
from collections import OrderedDict, defaultdict
from collections.abc import Iterable
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from ...money import parse_json_amount

SOURCE = "sage"
ZERO = Decimal(0)
CENT = Decimal("0.01")

TYPE_CLASSIFICATION = {
    "SALES": "Revenue", "OTHER_INCOME": "Revenue",
    "DIRECT_EXPENSES": "Expense", "OVERHEADS": "Expense", "DEPRECIATION": "Expense",
    "CURRENT_ASSETS": "Asset", "FIXED_ASSETS": "Asset", "FUTURE_ASSETS": "Asset", "BANK": "Asset",
    "CURRENT_LIABILITY": "Liability", "FUTURE_LIABILITY": "Liability", "LINE_OF_CREDIT": "Liability",
    "EQUITY": "Equity",
}
# Order matters: "COST_OF_SALES" is an expense, "ACCOUNTS_PAYABLE" a liability.
_WORDS = (
    (("liabilit", "payable", "creditor", "line_of_credit", "line of credit", "loan"), "Liability"),
    (("equity", "capital", "reserve", "retained"), "Equity"),
    (("expens", "expenditure", "cost", "overhead", "depreciation", "purchase"), "Expense"),
    (("income", "revenue", "sales"), "Revenue"),
    (("asset", "bank", "receivable", "debtor", "cash", "stock"), "Asset"),
)
PNL_SECTION_BY_TYPE = {"SALES": "Income", "DIRECT_EXPENSES": "Cost of Goods Sold", "OVERHEADS": "Expenses",
                       "DEPRECIATION": "Expenses", "OTHER_INCOME": "Other Income"}
BS_SECTION_BY_TYPE = {
    "BANK": ("Assets", "Current Assets"), "CURRENT_ASSETS": ("Assets", "Current Assets"),
    "FIXED_ASSETS": ("Assets", "Fixed Assets"), "FUTURE_ASSETS": ("Assets", "Other Assets"),
    "CURRENT_LIABILITY": ("Liabilities and Equity", "Liabilities", "Current Liabilities"),
    "LINE_OF_CREDIT": ("Liabilities and Equity", "Liabilities", "Current Liabilities"),
    "FUTURE_LIABILITY": ("Liabilities and Equity", "Liabilities", "Long-Term Liabilities"),
}


def _words(text: str) -> str | None:
    text = text.strip().lower()
    for words, cls in _WORDS:
        if any(w in text for w in words):
            return cls
    return None


def _bs_class(path: tuple[str, ...]) -> str:
    return "Asset" if path[0] == "Assets" else "Equity" if path[-1] == "Equity" else "Liability"


def _ref_id(value) -> str:
    return str((value or {}).get("id") or "") if isinstance(value, dict) else str(value or "")


def classification(account: dict) -> str | None:
    """Asset, Liability, Equity, Revenue or Expense for a Sage ledger account."""
    group = account.get("ledger_account_group") or {}
    if isinstance(group, dict):
        cls = _words(f"{group.get('id') or ''} {group.get('displayed_as') or ''}")
        if cls:
            return cls
    kind = account.get("ledger_account_type") or {}
    kind_id = _ref_id(kind).upper()
    if kind_id in TYPE_CLASSIFICATION:
        return TYPE_CLASSIFICATION[kind_id]
    name = kind.get("displayed_as") or "" if isinstance(kind, dict) else ""
    return _words(f"{kind_id} {name}")


def account_info(account: dict) -> dict:
    """The fields the ledger and reports need from a ``/ledger_accounts`` record."""
    kind = account.get("ledger_account_type") or {}
    kind_id = _ref_id(kind).upper()
    code = account.get("nominal_code")
    cls = classification(account)
    # The type picks the report section unless the group put the account in another class
    # (a credit card kept as a BANK account under a liability group, say).
    pnl = PNL_SECTION_BY_TYPE.get(kind_id)
    if pnl is None or (pnl in ("Income", "Other Income")) != (cls == "Revenue"):
        pnl = "Income" if cls == "Revenue" else "Expenses"
    bs = BS_SECTION_BY_TYPE.get(kind_id)
    if bs is None or _bs_class(bs) != cls:
        bs = {"Asset": ("Assets", "Other Assets"),
              "Liability": ("Liabilities and Equity", "Liabilities", "Current Liabilities"),
              "Equity": ("Liabilities and Equity", "Equity")}.get(cls)
    return {
        "id": str(account.get("id") or ""),
        "name": account.get("name") or account.get("display_name") or account.get("displayed_as") or "",
        "code": None if code in (None, "") else str(code),
        "type_id": kind_id or None,
        "type_name": kind.get("displayed_as") if isinstance(kind, dict) else None,
        "classification": cls,
        "pnl_section": pnl if cls in ("Revenue", "Expense") else None,
        "bs_section": bs if cls in ("Asset", "Liability", "Equity") else None,
    }


def _amount(value) -> Decimal:
    if value is None or value == "":
        return ZERO
    return parse_json_amount(value)


def _date(value) -> date | None:
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def parse_timestamp(value) -> datetime | None:
    if not value:
        return None
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def month_end(day: date) -> date:
    return day.replace(day=monthrange(day.year, day.month)[1])


def month_starts(start: date, end: date) -> list[date]:
    out, current = [], start.replace(day=1)
    while current <= end:
        out.append(current)
        current = date(current.year + current.month // 12, current.month % 12 + 1, 1)
    return out


def _anniversary(year_end: date, year: int) -> date:
    return date(year, year_end.month, min(year_end.day, monthrange(year, year_end.month)[1]))


def fiscal_year_start(as_of: date, year_end: date) -> date:
    """First day of the financial year containing ``as_of``; years end on anniversaries of ``year_end``."""
    end = _anniversary(year_end, as_of.year)
    if end < as_of:
        end = _anniversary(year_end, as_of.year + 1)
    return _anniversary(year_end, end.year - 1) + timedelta(days=1)


def fiscal_start_month(year_end: date) -> int:
    return (year_end + timedelta(days=1)).month


# -- general ledger -------------------------------------------------------------------------

_CUSTOMER_TYPES = ("SALES_", "CUSTOMER_")
_VENDOR_TYPES = ("PURCHASE_", "VENDOR_")


def ledger_rows(entries: Iterable[dict], transactions: dict[str, dict], accounts: dict[str, dict],
                tenant_id: str, company_name: str, currency: str) -> list[dict]:
    """General ledger rows from ``/ledger_entries``, joined to ``/transactions``."""
    rows = []
    for entry in entries:
        if entry.get("deleted"):
            continue
        entry_id = str(entry.get("id") or "")
        txn_ref = entry.get("transaction") or {}
        transaction_id = _ref_id(txn_ref)
        account_ref = entry.get("ledger_account") or {}
        account_id = _ref_id(account_ref)
        if not entry_id or not transaction_id or not account_id:
            raise ValueError(f"Sage ledger entry {entry_id or '?'} lacks its id, transaction or ledger account; "
                             "the ledger_entries attributes asked for may not be what Sage returns")
        transaction = {**(txn_ref if isinstance(txn_ref, dict) else {}), **transactions.get(transaction_id, {})}
        if transaction.get("deleted"):
            continue
        day = _date(entry.get("date")) or _date(transaction.get("date"))
        if day is None:
            continue
        debit, credit = _amount(entry.get("debit")), _amount(entry.get("credit"))
        if debit < 0:
            debit, credit = ZERO, credit - debit
        if credit < 0:
            debit, credit = debit - credit, ZERO
        info = accounts.get(account_id) or account_info(account_ref if isinstance(account_ref, dict) else {})
        kind = _ref_id(transaction.get("transaction_type")).upper() or "unknown"
        contact = entry.get("contact") or transaction.get("contact") or {}
        contact_type = ("Customer" if kind.startswith(_CUSTOMER_TYPES)
                        else "Vendor" if kind.startswith(_VENDOR_TYPES) else None) if _ref_id(contact) else None
        rows.append({
            "tenant_id": tenant_id, "source_system": SOURCE, "transaction_id": transaction_id,
            "transaction_type": kind, "line_item_id": entry_id, "transaction_date": day,
            "posting_date": parse_timestamp(entry.get("created_at")),
            "doc_number": transaction.get("reference") or None,
            "account_id": account_id, "account_code": info.get("code"),
            "account_name": info.get("name") or (account_ref.get("displayed_as") if isinstance(account_ref, dict)
                                                 else None) or account_id,
            "account_type": info.get("type_id") or "unknown", "account_sub_type": None,
            "account_classification": info.get("classification"),
            "debit": debit, "credit": credit, "amount": debit - credit,
            "currency": currency, "transaction_currency": None, "exchange_rate": None,
            "entity_name": company_name, "contact_type": contact_type,
            "contact_id": _ref_id(contact) or None,
            "contact_name": (contact.get("displayed_as") if isinstance(contact, dict) else None) or None,
            "class_id": None, "class_name": None, "location_id": None, "location_name": None,
            "memo": entry.get("description") or None, "is_adjustment": None, "is_deleted": False,
            "updated_at": parse_timestamp(entry.get("updated_at")),
            "source_ref": f"{SOURCE}:ledger_entries/{entry_id}",
        })
    return rows


# -- balances --------------------------------------------------------------------------------

Posting = tuple[str, date, Decimal]


def _cls(accounts: dict, account_id: str) -> str | None:
    return (accounts.get(account_id) or {}).get("classification")


def _profit(postings: Iterable[Posting], accounts: dict, start: date | None, end: date) -> Decimal:
    """Credit-positive P&L of postings ``(account_id, date, debit - credit)`` in ``start``..``end``."""
    total = ZERO
    for account_id, day, net in postings:
        if _cls(accounts, account_id) in ("Revenue", "Expense") and (start is None or day >= start) and day <= end:
            total -= net
    return total


def balances(postings: Iterable[Posting], accounts: dict, as_of: date, fiscal_start: date) -> dict[str, Decimal]:
    """Debit-positive balance per account at ``as_of``: balance-sheet accounts
    cumulative, income and expense accounts from ``fiscal_start``."""
    out: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for account_id, day, net in postings:
        if day > as_of or (_cls(accounts, account_id) in ("Revenue", "Expense") and day < fiscal_start):
            continue
        out[account_id] += net
    return out


RETAINED_ID = "retained-earnings"
RETAINED_NAME = "Retained Earnings (earlier years' profit)"


def trial_balance_rows(postings: list[Posting], accounts: dict, tenant_id: str, as_of: date, year_end: date,
                       currency: str) -> list[dict]:
    """A trial balance computed from the ledger. Earlier years' profit gets its
    own retained-earnings row so the debits equal the credits."""
    fy_start = fiscal_year_start(as_of, year_end)
    bal = balances(postings, accounts, as_of, fy_start)
    retained = _profit(postings, accounts, None, fy_start - timedelta(days=1))
    ordered = sorted(bal.items(), key=lambda kv: _sort_key(accounts)(kv[0]))
    rows = []
    for account_id, net in ordered + ([(RETAINED_ID, -retained)] if retained else []):
        if net == 0:
            continue
        info = accounts.get(account_id) or {}
        retained_row = account_id == RETAINED_ID
        rows.append({
            "tenant_id": tenant_id, "source_system": SOURCE, "as_of": as_of, "account_id": account_id,
            "account_code": info.get("code"),
            "account_name": RETAINED_NAME if retained_row else info.get("name") or account_id,
            "account_type": "EQUITY" if retained_row else info.get("type_id"),
            "classification": "Equity" if retained_row else info.get("classification"),
            "debit": net if net > 0 else ZERO, "credit": -net if net < 0 else ZERO, "currency": currency,
            "source_ref": f"{SOURCE}:computed/trial_balance?as_of={as_of.isoformat()}#{account_id}",
        })
    return rows


# -- report cells ------------------------------------------------------------------------------


class _Cells:
    """Builds ``report_cells`` rows for one report."""

    def __init__(self, tenant_id: str, report_name: str, report_key: str, columns: list[tuple],
                 start: date | None, end: date, basis: str | None, currency: str, origin: str = "computed") -> None:
        self.args = (tenant_id, report_name, report_key, start, end, basis, currency)
        self.origin = origin
        self.columns = columns
        self.rows: list[dict] = []
        self.index = 0

    def add(self, kind: str, group: str | None, path: tuple[str, ...], label: str, ref: str | None,
            values: list[Decimal | None], texts: list[str] | None = None) -> None:
        """One report row: an amount per column, or text for the columns ``texts`` covers."""
        tenant_id, report_name, report_key, start, end, basis, currency = self.args
        self.index += 1
        texts = texts or []
        for i, ((title, col_start, col_end), value) in enumerate(zip(self.columns, values), start=1):
            text = texts[i - 1] if i <= len(texts) else None if value is None else f"{value:.2f}"
            self.rows.append({
                "tenant_id": tenant_id, "source_system": SOURCE, "report_name": report_name,
                "report_key": report_key, "start_date": start, "end_date": end, "basis": basis,
                "currency": currency, "row_index": self.index, "row_kind": kind, "row_group": group,
                "row_path": " > ".join(path) or None, "row_label": label, "row_ref": ref,
                "column_index": i, "column_key": title, "column_title": title,
                "column_start": col_start, "column_end": col_end,
                "value_text": text, "value_amount": value,
                "source_ref": f"{SOURCE}:{self.origin}/{report_name}?key={report_key}#row={self.index}&col={i}",
            })


def _label(accounts: dict, account_id: str) -> str:
    return (accounts.get(account_id) or {}).get("name") or account_id


def _sort_key(accounts: dict):
    def key(account_id: str):
        code = (accounts.get(account_id) or {}).get("code") or ""
        return (code.zfill(12) if code.isdigit() else code, _label(accounts, account_id).lower())
    return key


PNL_SECTIONS = (  # (title, sign: +1 credit-positive, -1 debit-positive), laid out like QuickBooks'
    ("Income", 1), ("Cost of Goods Sold", -1), ("Expenses", -1), ("Other Income", 1), ("Other Expenses", -1),
)


def profit_and_loss_cells(postings: list[Posting], accounts: dict, tenant_id: str, report_key: str, start: date,
                          end: date, basis: str, currency: str) -> list[dict]:
    """P&L by month with a Total column, in the same layout as the Zoho and QuickBooks connectors."""
    months = month_starts(start, end)
    columns = [(f"{m:%b %Y}", m, month_end(m)) for m in months] + [("Total", months[0], month_end(months[-1]))]
    per: dict[str, list[Decimal]] = defaultdict(lambda: [ZERO] * len(months))
    for account_id, day, net in postings:
        if _cls(accounts, account_id) not in ("Revenue", "Expense") or not months[0] <= day <= end:
            continue
        per[account_id][(day.year - months[0].year) * 12 + day.month - months[0].month] += net
    cells = _Cells(tenant_id, "ProfitAndLoss", report_key, columns, months[0], month_end(months[-1]), basis,
                   currency)
    totals: dict[str, list[Decimal]] = {}
    gross = operating = [ZERO] * len(months)
    for title, sign in PNL_SECTIONS:
        ids = sorted((a for a in per if (accounts.get(a) or {}).get("pnl_section") == title), key=_sort_key(accounts))
        section = [ZERO] * len(months)
        for account_id in ids:
            values = [-v if sign > 0 else v for v in per[account_id]]
            section = [s + v for s, v in zip(section, values)]
            cells.add("data", None, (title,), _label(accounts, account_id), account_id,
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


def balance_sheet_cells(postings: list[Posting], accounts: dict, tenant_id: str, report_key: str, start: date,
                        end: date, year_end: date, basis: str, currency: str) -> list[dict]:
    """Balance sheet at each month end, in the same layout as the Zoho and QuickBooks connectors."""
    months = month_starts(start, end)
    columns = [(f"{m:%b %Y}", m, month_end(m)) for m in months]
    by_col: list[dict[str, Decimal]] = []
    retained, net_income = [], []
    for m in months:
        as_of = min(month_end(m), end)
        fy_start = fiscal_year_start(as_of, year_end)
        bal = balances(postings, accounts, as_of, fy_start)
        by_col.append({a: v for a, v in bal.items() if (accounts.get(a) or {}).get("bs_section")})
        retained.append(_profit(postings, accounts, None, fy_start - timedelta(days=1)))
        net_income.append(_profit(postings, accounts, fy_start, as_of))
    ids = {a for col in by_col for a in col}
    cells = _Cells(tenant_id, "BalanceSheet", report_key, columns, months[0], end, basis, currency)

    def section_rows(path: tuple[str, ...], sign: int) -> list[Decimal]:
        section = [ZERO] * len(months)
        for account_id in sorted((a for a in ids if (accounts.get(a) or {}).get("bs_section") == path),
                                 key=_sort_key(accounts)):
            values = [sign * col.get(account_id, ZERO) for col in by_col]
            if any(values):
                section = [s + v for s, v in zip(section, values)]
                cells.add("data", None, path, _label(accounts, account_id), account_id, values)
        return section

    def total(path: tuple[str, ...], label: str, values: list[Decimal]) -> None:
        cells.add("summary", label.replace(" ", "").replace("-", ""), path, label, None, values)

    assets = [ZERO] * len(months)
    for sub in ("Current Assets", "Fixed Assets", "Other Assets"):
        part = section_rows(("Assets", sub), 1)
        if any(part):
            total(("Assets", sub), f"Total {sub}", part)
        assets = [a + p for a, p in zip(assets, part)]
    total(("Assets",), "Total Assets", assets)
    liabilities = [ZERO] * len(months)
    for sub in ("Current Liabilities", "Long-Term Liabilities"):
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


# -- Sage's own trial balance (UK, Ireland, Canada) --------------------------------------------

TB_COLUMNS = ("Opening Debit", "Opening Credit", "Debit", "Credit", "Closing Debit", "Closing Credit")


def sage_trial_balance_cells(body: dict, tenant_id: str, report_key: str, start: date, end: date,
                             currency: str) -> list[dict]:
    """``GET /trial_balance`` as returned, one row per ledger account."""
    cells = _Cells(tenant_id, "SageTrialBalance", report_key, [(t, start, end) for t in TB_COLUMNS], start, end,
                   None, currency, origin="trial_balance")
    for account in body.get("ledger_accounts") or []:
        opening, closing = account.get("opening_balance") or {}, account.get("closing_balance") or {}
        values = [_amount(opening.get("debit")), _amount(opening.get("credit")), _amount(account.get("debit")),
                  _amount(account.get("credit")), _amount(closing.get("debit")), _amount(closing.get("credit"))]
        cells.add("data", None, (), account.get("displayed_as") or _ref_id(account), _ref_id(account), values)
    return cells.rows


def tie_out(body: dict, postings: list[Posting], accounts: dict, start: date, end: date,
            limit: int = 20) -> list[str]:
    """Where Sage's trial balance and the stored ledger disagree.

    Compares each account's movement in ``start``..``end`` (debit minus credit,
    the same whether Sage reports gross or net movement), and the closing
    balance of asset and liability accounts. Income, expense and equity closing
    balances are not compared: the docs do not say whether Sage carries profit
    into a new year by journal or only in its reports.
    """
    moved: dict[str, Decimal] = defaultdict(lambda: ZERO)
    closing: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for account_id, day, net in postings:
        if day <= end:
            closing[account_id] += net
            if day >= start:
                moved[account_id] += net
    problems, seen = [], set()
    for account in body.get("ledger_accounts") or []:
        account_id = _ref_id(account)
        seen.add(account_id)
        name = account.get("displayed_as") or account_id
        theirs = _amount(account.get("debit")) - _amount(account.get("credit"))
        if abs(theirs - moved[account_id]) >= CENT:
            problems.append(f"{name}: Sage moved {theirs:.2f}, the ledger {moved[account_id]:.2f}")
        if _cls(accounts, account_id) in ("Asset", "Liability"):
            close = account.get("closing_balance") or {}
            theirs = _amount(close.get("debit")) - _amount(close.get("credit"))
            if abs(theirs - closing[account_id]) >= CENT:
                problems.append(f"{name}: Sage closes at {theirs:.2f}, the ledger at {closing[account_id]:.2f}")
    for account_id, net in sorted(moved.items()):
        if account_id not in seen and net:
            problems.append(f"{_label(accounts, account_id)}: the ledger moved {net:.2f}, Sage's trial balance "
                            "does not list the account")
    if len(problems) > limit:
        problems = problems[:limit] + [f"... and {len(problems) - limit} more"]
    return problems


# -- aging -------------------------------------------------------------------------------------

AGING_BUCKETS = ("Current", "1 - 30", "31 - 60", "61 - 90", "91 and over")
NOT_OPEN = frozenset({"DRAFT", "PRO_FORMA", "PRO-FORMA", "PROFORMA", "VOID", "PAID", "DELETED"})


def open_items(documents: Iterable[dict], as_of: date) -> list[dict]:
    """Open sales or purchase invoices with their base-currency balance, days past due and bucket."""
    out, seen = [], set()
    for doc in documents:
        doc_id = str(doc.get("id") or "")
        status = _ref_id(doc.get("status")).upper()
        if not doc_id or doc_id in seen or status in NOT_OPEN or doc.get("deleted_at"):
            continue
        seen.add(doc_id)
        outstanding, total = _amount(doc.get("outstanding_amount")), _amount(doc.get("total_amount"))
        base_total = doc.get("base_currency_total_amount")
        base_total = total if base_total is None else _amount(base_total)
        base_outstanding = doc.get("base_currency_outstanding_amount")
        if base_outstanding is not None:
            balance = _amount(base_outstanding)
        else:  # in proportion to the base-currency total, so the exchange rate's direction does not matter
            balance = base_total * outstanding / total if total else outstanding
        balance = balance.quantize(CENT)
        due = _date(doc.get("due_date")) or _date(doc.get("date"))
        if balance == 0 or due is None:
            continue
        days = (as_of - due).days
        contact = doc.get("contact") or {}
        out.append({
            "_id": doc_id, "_balance": balance, "_total": base_total.quantize(CENT), "_days": days,
            "_bucket": 0 if days <= 0 else 1 if days <= 30 else 2 if days <= 60 else 3 if days <= 90 else 4,
            "_contact_id": _ref_id(contact),
            "_contact_name": doc.get("contact_name") or (contact.get("displayed_as") if isinstance(contact, dict)
                                                         else "") or "",
            "_number": doc.get("invoice_number") or doc.get("vendor_reference") or doc.get("reference")
            or doc.get("displayed_as") or "",
            "_date": str(doc.get("date") or ""), "_due": str(doc.get("due_date") or ""),
        })
    return out


def aging_summary_cells(items: list[dict], tenant_id: str, report_name: str, report_key: str, as_of: date,
                        currency: str) -> list[dict]:
    """One row per customer or supplier, buckets by days past due, a TOTAL row."""
    totals: OrderedDict[str, dict] = OrderedDict()
    for item in items:
        entry = totals.setdefault(item["_contact_id"], {"name": item["_contact_name"], "buckets": [ZERO] * 5})
        entry["buckets"][item["_bucket"]] += item["_balance"]
    columns = [(t, None, None) for t in AGING_BUCKETS + ("Total",)]
    cells = _Cells(tenant_id, report_name, report_key, columns, None, as_of, None, currency)
    grand = [ZERO] * 6
    for ref, entry in sorted(totals.items(), key=lambda kv: kv[1]["name"].lower()):
        values = entry["buckets"] + [sum(entry["buckets"], ZERO)]
        grand = [g + v for g, v in zip(grand, values)]
        cells.add("data", None, (), entry["name"], ref or None, [v or None for v in values])
    cells.add("summary", "GrandTotal", (), "TOTAL", None, grand)
    return cells.rows


def aging_detail_cells(items: list[dict], kind: str, tenant_id: str, report_name: str, report_key: str,
                       as_of: date, currency: str) -> list[dict]:
    """One row per open invoice, in sections by age, like QuickBooks' detail report."""
    titles = ("Date", "Transaction Type", "Num", "Name", "Due Date", "Past Due", "Amount", "Open Balance")
    cells = _Cells(tenant_id, report_name, report_key, [(t, None, None) for t in titles], None, as_of, None,
                   currency)
    section_titles = ("Current", "1 - 30 days past due", "31 - 60 days past due", "61 - 90 days past due",
                      "91 or more days past due")
    for bucket, title in enumerate(section_titles):
        docs = sorted((i for i in items if i["_bucket"] == bucket), key=lambda i: (i["_due"], i["_id"]))
        for item in docs:
            texts = [item["_date"], kind, str(item["_number"]), item["_contact_name"], item["_due"],
                     str(max(item["_days"], 0))]
            cells.add("data", None, (title,), item["_contact_name"], item["_id"],
                      [None] * 6 + [item["_total"], item["_balance"]], texts)
        if docs:
            cells.add("summary", None, (title,), f"Total for {title}", None,
                      [None] * 6 + [sum((i["_total"] for i in docs), ZERO), sum((i["_balance"] for i in docs), ZERO)])
    cells.add("summary", "GrandTotal", (), "TOTAL", None,
              [None] * 6 + [sum((i["_total"] for i in items), ZERO), sum((i["_balance"] for i in items), ZERO)])
    return cells.rows
