"""The standard chart every member's accounts are mapped to.

A chart is a list of :class:`StandardAccount`: a code, a name and a
**section**. The section fixes the account's classification and where it sits
on the consolidated statements:

=====================  ==============  ==============================================
section                classification  statement, position
=====================  ==============  ==============================================
current_assets         Asset           balance sheet, Assets > Current Assets
fixed_assets           Asset           balance sheet, Assets > Fixed Assets
other_assets           Asset           balance sheet, Assets > Other Assets
current_liabilities    Liability       balance sheet, Liabilities > Current Liabilities
long_term_liabilities  Liability       balance sheet, Liabilities > Long-Term Liabilities
equity                 Equity          balance sheet, Equity
revenue                Revenue         P&L, Income
cogs                   Expense         P&L, Cost of Goods Sold
operating_expenses     Expense         P&L, Expenses
other_income           Revenue         P&L, Other Income
other_expenses         Expense         P&L, Other Expenses
=====================  ==============  ==============================================

These are the sections the connectors' own P&L and balance sheet use, so the
consolidated reports have the same row layout.

``keywords`` help the suggester (:mod:`.suggest`) recognise source accounts by
name, e.g. "checking" or "bank" for cash. ``role`` marks accounts the
consolidation itself posts to or falls back on:

* ``cta``: currency translation adjustment, an Equity account. Required once
  any member reports in a currency other than the group's.
* ``retained_earnings``: an Equity account. Elimination entries' P&L lines
  dated before the current fiscal year land here, the way a member's own
  trial balance rolls earlier years' profit into retained earnings.
* ``section_default``: where the suggester puts an account of that section
  whose name and code match nothing better. At most one per section;
  without one, the section's first account by code is used.

:data:`DEFAULT_CHART` is a 36-account chart: enough for a proper consolidated
P&L and balance sheet, including intercompany receivable and payable lines to
eliminate. A group can replace it with its own chart; :func:`validate_chart`
checks unique codes, known sections and classifications, and the roles.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..ledger import CLASSIFICATIONS
from .errors import ChartError

BALANCE_SHEET = "BalanceSheet"
PROFIT_AND_LOSS = "ProfitAndLoss"


@dataclass(frozen=True)
class Section:
    key: str
    title: str
    classification: str
    statement: str
    path: tuple[str, ...]  # row_path of the section in the report layout

    @property
    def sign(self) -> int:
        """+1 when the section's normal balance is a debit (assets, expenses)."""
        return 1 if self.classification in ("Asset", "Expense") else -1


_LE = "Liabilities and Equity"
SECTIONS: tuple[Section, ...] = (
    Section("current_assets", "Current Assets", "Asset", BALANCE_SHEET, ("Assets", "Current Assets")),
    Section("fixed_assets", "Fixed Assets", "Asset", BALANCE_SHEET, ("Assets", "Fixed Assets")),
    Section("other_assets", "Other Assets", "Asset", BALANCE_SHEET, ("Assets", "Other Assets")),
    Section("current_liabilities", "Current Liabilities", "Liability", BALANCE_SHEET,
            (_LE, "Liabilities", "Current Liabilities")),
    Section("long_term_liabilities", "Long-Term Liabilities", "Liability", BALANCE_SHEET,
            (_LE, "Liabilities", "Long-Term Liabilities")),
    Section("equity", "Equity", "Equity", BALANCE_SHEET, (_LE, "Equity")),
    Section("revenue", "Income", "Revenue", PROFIT_AND_LOSS, ("Income",)),
    Section("cogs", "Cost of Goods Sold", "Expense", PROFIT_AND_LOSS, ("Cost of Goods Sold",)),
    Section("operating_expenses", "Expenses", "Expense", PROFIT_AND_LOSS, ("Expenses",)),
    Section("other_income", "Other Income", "Revenue", PROFIT_AND_LOSS, ("Other Income",)),
    Section("other_expenses", "Other Expenses", "Expense", PROFIT_AND_LOSS, ("Other Expenses",)),
)
SECTION: dict[str, Section] = {s.key: s for s in SECTIONS}

CTA = "cta"
RETAINED_EARNINGS = "retained_earnings"
SECTION_DEFAULT = "section_default"
ROLES = (CTA, RETAINED_EARNINGS, SECTION_DEFAULT)


@dataclass(frozen=True)
class StandardAccount:
    code: str
    name: str
    section: str
    keywords: tuple[str, ...] = ()
    role: str | None = None
    classification: str | None = None  # taken from the section when left out

    def __post_init__(self) -> None:
        object.__setattr__(self, "keywords", tuple(self.keywords or ()))
        if self.classification is None and self.section in SECTION:
            object.__setattr__(self, "classification", SECTION[self.section].classification)

    @property
    def statement(self) -> str:
        return SECTION[self.section].statement

    @property
    def is_balance_sheet(self) -> bool:
        return self.statement == BALANCE_SHEET


@dataclass(frozen=True)
class StandardChart:
    name: str
    accounts: tuple[StandardAccount, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        object.__setattr__(self, "accounts", tuple(self.accounts))

    def get(self, code: str | None) -> StandardAccount | None:
        return next((a for a in self.accounts if a.code == code), None)

    def __contains__(self, code: object) -> bool:
        return self.get(code) is not None  # type: ignore[arg-type]

    def in_section(self, section: str) -> list[StandardAccount]:
        return sorted((a for a in self.accounts if a.section == section), key=lambda a: a.code)

    def with_role(self, role: str, section: str | None = None) -> StandardAccount | None:
        return next((a for a in self.accounts if a.role == role and (section is None or a.section == section)), None)

    def section_default(self, section: str) -> StandardAccount | None:
        accounts = self.in_section(section)
        return self.with_role(SECTION_DEFAULT, section) or (accounts[0] if accounts else None)

    def ordered(self) -> list[StandardAccount]:
        """Accounts in report order: by section, then code."""
        order = {s.key: i for i, s in enumerate(SECTIONS)}
        return sorted(self.accounts, key=lambda a: (order.get(a.section, len(order)), a.code))


def validate_chart(chart: StandardChart) -> StandardChart:
    """Return ``chart`` if it is usable, else raise :class:`ChartError` with every problem."""
    problems: list[str] = []
    if not (chart.name or "").strip():
        problems.append("the chart needs a name")
    if not chart.accounts:
        problems.append("the chart has no accounts")
    seen: set[str] = set()
    roles: dict[tuple[str, str | None], str] = {}
    for account in chart.accounts:
        code = (account.code or "").strip()
        label = code or repr(account.name)
        if not code:
            problems.append(f"account {account.name!r} has no code")
        elif code != account.code:
            problems.append(f"code {account.code!r} has surrounding spaces")
        elif code in seen:
            problems.append(f"code {code} is used more than once")
        seen.add(code)
        if not (account.name or "").strip():
            problems.append(f"account {label} has no name")
        section = SECTION.get(account.section)
        if section is None:
            problems.append(f"account {label} has unknown section {account.section!r} "
                            f"(known: {', '.join(SECTION)})")
        if account.classification not in CLASSIFICATIONS:
            problems.append(f"account {label} has unknown classification {account.classification!r} "
                            f"(known: {', '.join(CLASSIFICATIONS)})")
        elif section is not None and account.classification != section.classification:
            problems.append(f"account {label} is {account.classification} but section {section.key} "
                            f"holds {section.classification} accounts")
        if account.role is not None:
            if account.role not in ROLES:
                problems.append(f"account {label} has unknown role {account.role!r} (known: {', '.join(ROLES)})")
                continue
            if account.role in (CTA, RETAINED_EARNINGS) and account.section != "equity":
                problems.append(f"account {label} has role {account.role} but is not in the equity section")
            key = (account.role, account.section if account.role == SECTION_DEFAULT else None)
            if key in roles:
                where = f" in section {account.section}" if account.role == SECTION_DEFAULT else ""
                problems.append(f"role {account.role}{where} is on both {roles[key]} and {label}")
            roles[key] = label
        for keyword in account.keywords:
            if not isinstance(keyword, str) or not keyword.strip():
                problems.append(f"account {label} has a blank keyword")
    if problems:
        raise ChartError(problems)
    return chart


def _a(code: str, name: str, section: str, *keywords: str, role: str | None = None) -> StandardAccount:
    return StandardAccount(code, name, section, keywords, role)


DEFAULT_CHART = StandardChart("yoraito-default", (
    # current assets
    _a("1000", "Cash and Cash Equivalents", "current_assets", "cash", "bank", "checking", "chequing", "savings",
       "petty cash", "money market", "undeposited funds", "cash on hand"),
    _a("1100", "Accounts Receivable", "current_assets", "receivable", "accounts receivable", "debtors",
       "trade receivable"),
    _a("1200", "Inventory", "current_assets", "inventory", "stock", "finished goods", "raw materials"),
    _a("1300", "Prepaid Expenses and Other Current Assets", "current_assets", "prepaid", "prepayment", "deposit",
       "input tax", "tax receivable", "other current asset", role=SECTION_DEFAULT),
    _a("1400", "Intercompany Receivable", "current_assets", "intercompany", "intercompany receivable", "due from"),
    # fixed assets
    _a("1500", "Property, Plant and Equipment", "fixed_assets", "equipment", "furniture", "fixtures", "vehicle",
       "building", "computer", "machinery", "plant", "property", "leasehold", "land", role=SECTION_DEFAULT),
    _a("1590", "Accumulated Depreciation", "fixed_assets", "accumulated depreciation", "accumulated"),
    # other assets
    _a("1700", "Intangible Assets", "other_assets", "intangible", "goodwill", "software", "trademark", "patent"),
    _a("1800", "Other Non-Current Assets", "other_assets", "investment", "security deposit", "long term",
       role=SECTION_DEFAULT),
    # current liabilities
    _a("2000", "Accounts Payable", "current_liabilities", "payable", "accounts payable", "creditors",
       "trade payable"),
    _a("2100", "Credit Cards", "current_liabilities", "credit card", "card"),
    _a("2200", "Accrued and Other Current Liabilities", "current_liabilities", "accrued", "accrual",
       "deferred revenue", "unearned", "payroll liabilities", "wages payable", "other current liability",
       role=SECTION_DEFAULT),
    _a("2300", "Sales Tax and VAT Payable", "current_liabilities", "sales tax", "vat", "gst", "tax payable",
       "output tax", "tax"),
    _a("2400", "Intercompany Payable", "current_liabilities", "intercompany", "intercompany payable", "due to"),
    # long-term liabilities
    _a("2700", "Long-Term Debt", "long_term_liabilities", "loan", "debt", "note payable", "notes payable",
       "mortgage", "borrowing"),
    _a("2800", "Other Long-Term Liabilities", "long_term_liabilities", role=SECTION_DEFAULT),
    # equity
    _a("3000", "Share Capital", "equity", "share capital", "capital", "common stock", "owner investment",
       "owners investment", "contributed capital", "paid in"),
    _a("3100", "Retained Earnings", "equity", "retained earnings", "retained", role=RETAINED_EARNINGS),
    _a("3200", "Other Equity", "equity", "opening balance", "drawings", "draw", "distribution", "dividend",
       role=SECTION_DEFAULT),
    _a("3900", "Currency Translation Adjustment", "equity", "translation", "translation reserve", role=CTA),
    # income
    _a("4000", "Sales Revenue", "revenue", "sales", "revenue", "turnover", "product", role=SECTION_DEFAULT),
    _a("4100", "Service Revenue", "revenue", "service", "services", "consulting", "fee income", "fees earned"),
    # cost of goods sold
    _a("5000", "Cost of Goods Sold", "cogs", "cost of goods sold", "cost of sales", "cogs", "purchases",
       "direct cost"),
    # operating expenses
    _a("6000", "Salaries and Wages", "operating_expenses", "salary", "salaries", "wages", "payroll", "staff",
       "employee", "superannuation", "pension", "benefits"),
    _a("6100", "Rent and Occupancy", "operating_expenses", "rent", "lease", "occupancy", "utilities",
       "electricity"),
    _a("6200", "Professional Fees", "operating_expenses", "professional", "legal", "accounting", "audit",
       "consulting"),
    _a("6300", "Marketing and Advertising", "operating_expenses", "marketing", "advertising", "promotion"),
    _a("6400", "Depreciation and Amortization", "operating_expenses", "depreciation", "amortization",
       "amortisation"),
    _a("6500", "Travel and Entertainment", "operating_expenses", "travel", "meals", "entertainment"),
    _a("6900", "Other Operating Expenses", "operating_expenses", "office supplies", "bank charges", "general",
       "miscellaneous", "insurance", "subscriptions", role=SECTION_DEFAULT),
    # other income
    _a("7000", "Interest Income", "other_income", "interest"),
    _a("7100", "Other Income", "other_income", "other income", "gain", role=SECTION_DEFAULT),
    # other expenses
    _a("8000", "Interest Expense", "other_expenses", "interest"),
    _a("8100", "Foreign Exchange Gains and Losses", "other_expenses", "exchange", "currency", "fx", "forex"),
    _a("8200", "Income Tax Expense", "other_expenses", "income tax", "corporation tax", "tax expense"),
    _a("8900", "Other Expenses", "other_expenses", role=SECTION_DEFAULT),
))
