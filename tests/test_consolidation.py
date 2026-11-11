"""Chart-of-accounts mapping and consolidation of three small companies kept in
a temporary SnapshotStore, as the connectors would have stored them:

* Acme US on QuickBooks (``qbo-100``, USD, the group's currency), ledger by month;
* Acme UK on Xero (``xero-uk``, GBP), no ledger (Xero below the Advanced tier),
  a monthly P&L report instead;
* Acme India on Zoho (``zoho-in``, INR), ledger by month and Zoho's computed
  retained-earnings row in the trial balance.

The US company has lent 1,200 USD to the UK company (1,000 GBP at the 1.20
closing rate) and charged it a 1,200 USD management fee in March.
"""

import json
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from yoraito_core.connectors.quickbooks.pull import report_key
from yoraito_core.consolidation import (
    AVERAGE,
    CLOSING,
    DEFAULT_CHART,
    ChartError,
    ConsolidationError,
    EliminationLine,
    FxRate,
    MappingError,
    MappingIncompleteError,
    MissingDataError,
    MissingRateError,
    SourceAccount,
    StandardAccount,
    StandardChart,
    add_elimination,
    confirm_rules,
    consolidated_profit_and_loss,
    consolidated_trial_balance,
    create_group,
    delete_fx_rate,
    list_groups,
    load_chart,
    load_eliminations,
    load_group,
    load_mapping,
    set_chart,
    set_fx_rates,
    set_rule,
    suggest_mappings,
    suggest_rule,
    update_group,
    validate_chart,
    validate_mapping,
    write_consolidation,
)
from yoraito_core.ledger import to_table
from yoraito_core.storage import SnapshotStore

D = Decimal
AS_OF = date(2026, 3, 31)
JAN, FEB, MAR = date(2026, 1, 1), date(2026, 2, 1), date(2026, 3, 1)
NOW = datetime(2026, 4, 2, 9, 0, tzinfo=timezone.utc)
GROUP = "group-acme"
US, UK, IN = "qbo-100", "xero-uk", "zoho-in"
WHO = "controller@acme.test"

# (id, code, name, type, classification, trial balance debit-positive)
US_ACCOUNTS = [
    ("35", None, "Checking", "Bank", "Asset", 10000),
    ("84", None, "Accounts Receivable (A/R)", "Accounts Receivable", "Asset", 3000),
    ("90", None, "Due from Acme UK", "Other Current Asset", "Asset", 1200),
    ("33", None, "Accounts Payable (A/P)", "Accounts Payable", "Liability", -1500),
    ("2", None, "Opening Balance Equity", "Equity", "Equity", -6000),
    ("3", None, "Retained Earnings", "Equity", "Equity", -2000),
    ("1", None, "Sales of Product Income", "Income", "Revenue", -9000),
    ("11", None, "Management Fees", "Income", "Revenue", -1200),
    ("80", None, "Cost of Goods Sold", "Cost of Goods Sold", "Expense", 4000),
    ("7", None, "Rent or Lease", "Expense", "Expense", 1000),
    ("9", None, "Uncategorized Expense", "Expense", "Expense", 500),
]
UK_ACCOUNTS = [
    ("b-bank", "090", "Business Bank Account", "BANK", "ASSET", 6000),
    ("b-ar", "610", "Accounts Receivable", "CURRENT", "ASSET", 2000),
    ("b-ic", "820", "Intercompany Payable - Acme US", "CURRLIAB", "LIABILITY", -1000),
    ("b-ap", "800", "Accounts Payable", "CURRLIAB", "LIABILITY", -800),
    ("b-cap", "970", "Owner A Share Capital", "EQUITY", "EQUITY", -2000),
    ("b-re", "960", "Retained Earnings", "EQUITY", "EQUITY", -1200),
    ("b-sales", "200", "Sales", "REVENUE", "REVENUE", -6000),
    ("b-mgmt", "480", "Management Fees", "OVERHEADS", "EXPENSE", 1000),
    ("b-wages", "477", "Wages and Salaries", "WAGESEXPENSE", "EXPENSE", 2000),
]
IN_ACCOUNTS = [
    ("c-bank", "1000", "HDFC Current Account", "bank", None, 500000),
    ("c-stock", "1400", "Inventory Asset", "stock", None, 200000),
    ("c-ap", "2000", "Trade Creditors", "accounts_payable", None, -150000),
    ("c-gst", "2300", "GST Payable", "output_tax", None, -50000),
    ("c-cap", "3000", "Share Capital", "equity", None, -300000),
    ("c-sales", "4000", "Sales", "income", None, -400000),
    ("c-cogs", "5000", "Cost of Goods Sold", "cost_of_goods_sold", None, 250000),
    ("c-rent", "6000", "Office Rent", "expense", None, 50000),
]
ZOHO_CLASS = {"bank": "Asset", "stock": "Asset", "accounts_payable": "Liability", "output_tax": "Liability",
              "equity": "Equity", "income": "Revenue", "cost_of_goods_sold": "Expense", "expense": "Expense"}

# monthly P&L movement, debit-positive: account -> (Jan, Feb, Mar)
US_MONTHS = {"1": (-3000, -3000, -3000), "11": (0, 0, -1200), "80": (1500, 1000, 1500), "7": (300, 300, 400),
             "9": (0, 0, 500)}
UK_MONTHS = {"b-sales": (2000, 2000, 2000), "b-mgmt": (None, None, 1000), "b-wages": (700, 700, 600)}  # as shown
IN_MONTHS = {"c-sales": (-100000, -150000, -150000), "c-cogs": (60000, 90000, 100000),
             "c-rent": (15000, 15000, 20000)}

RATES = [
    FxRate("GBP", "USD", CLOSING, AS_OF, D("1.20")),
    FxRate("GBP", "USD", AVERAGE, AS_OF, D("1.25"), start_date=JAN),
    FxRate("GBP", "USD", AVERAGE, date(2026, 1, 31), D("1.30"), start_date=JAN),
    FxRate("GBP", "USD", AVERAGE, date(2026, 2, 28), D("1.25"), start_date=FEB),
    FxRate("GBP", "USD", AVERAGE, AS_OF, D("1.20"), start_date=MAR),
    FxRate("INR", "USD", CLOSING, AS_OF, D("0.012")),
    FxRate("INR", "USD", AVERAGE, AS_OF, D("0.0125"), start_date=JAN),
    FxRate("INR", "USD", AVERAGE, date(2026, 1, 31), D("0.013"), start_date=JAN),
    FxRate("INR", "USD", AVERAGE, date(2026, 2, 28), D("0.0125"), start_date=FEB),
    FxRate("INR", "USD", AVERAGE, AS_OF, D("0.012"), start_date=MAR),
]


# -- building the members' stored data ------------------------------------------------------------------


def _master_row(tenant, system, account_id, code, name, record):
    return {"tenant_id": tenant, "source_system": system, "entity_type": "Account", "entity_id": account_id,
            "name": name, "fully_qualified_name": name if system == "quickbooks" else None, "code": code,
            "active": True, "parent_id": None, "updated_at": None, "record_json": json.dumps(record),
            "source_ref": f"{system}:Account/{account_id}"}


def _tb_row(tenant, system, account_id, code, name, account_type, classification, amount, currency):
    amount = D(amount)
    return {"tenant_id": tenant, "source_system": system, "as_of": AS_OF, "account_id": account_id,
            "account_code": code, "account_name": name, "account_type": account_type,
            "classification": classification, "debit": max(amount, D(0)), "credit": max(-amount, D(0)),
            "currency": currency, "source_ref": f"{system}:TrialBalance#{account_id}"}


def _gl_rows(tenant, system, currency, accounts, months, month):
    """One journal per account and month, the other side to the first account (bank)."""
    rows = []
    bank = accounts[0]
    for account_id, amounts in months.items():
        amount = amounts[month.month - 1]
        if not amount:
            continue
        account = next(a for a in accounts if a[0] == account_id)
        for line, (acc, value) in enumerate(((account, D(amount)), (bank, -D(amount)))):
            rows.append({
                "tenant_id": tenant, "source_system": system, "transaction_id": f"{account_id}-{month:%m}",
                "transaction_type": "journal", "line_item_id": f"{account_id}-{month:%m}-{line}",
                "transaction_date": month.replace(day=15), "account_id": acc[0], "account_code": acc[1],
                "account_name": acc[2], "account_type": acc[3],
                "account_classification": acc[4] if system != "zoho" else ZOHO_CLASS[acc[3]],
                "debit": max(value, D(0)), "credit": max(-value, D(0)), "amount": value, "currency": currency,
                "entity_name": tenant, "is_deleted": False, "source_ref": f"{system}:gl#{account_id}-{month:%m}"})
    return rows


def _write_gl(store, tenant, system, currency, accounts, months):
    for month in (JAN, FEB, MAR):
        store.write(tenant, "general_ledger", to_table("general_ledger", _gl_rows(tenant, system, currency, accounts,
                                                                                    months, month)),
                    {"month": f"{month:%Y-%m}"}, partition=f"Accrual.{month:%Y-%m}")


def _uk_pnl_cells():
    """Acme UK's own monthly P&L, as the Xero connector stores it."""
    columns = [("31 Jan 26", JAN, date(2026, 1, 31)), ("28 Feb 26", FEB, date(2026, 2, 28)),
               ("31 Mar 26", MAR, AS_OF)]
    key = report_key("ProfitAndLoss", start_date="2026-01-01", end_date="2026-03-31", summarize_column_by="Month",
                     accounting_method="Accrual")
    rows = [("data", "Income", "Sales", "b-sales"), ("summary", "Income", "Total Income", None),
            ("data", "Less Operating Expenses", "Management Fees", "b-mgmt"),
            ("data", "Less Operating Expenses", "Wages and Salaries", "b-wages"),
            ("summary", "Less Operating Expenses", "Total Operating Expenses", None)]
    totals = {"Total Income": (2000, 2000, 2000), "Total Operating Expenses": (700, 700, 1600)}
    out = []
    for row_index, (kind, path, label, ref) in enumerate(rows, start=1):
        values = UK_MONTHS.get(ref) or totals[label]
        for column_index, ((title, start, end), value) in enumerate(zip(columns, values), start=1):
            out.append({"tenant_id": UK, "source_system": "xero", "report_name": "ProfitAndLoss", "report_key": key,
                        "start_date": JAN, "end_date": AS_OF, "basis": "Accrual", "currency": "GBP",
                        "row_index": row_index, "row_kind": kind, "row_group": None, "row_path": path,
                        "row_label": label, "row_ref": ref, "column_index": column_index, "column_key": title,
                        "column_title": title, "column_start": start, "column_end": end,
                        "value_text": None if value is None else str(value),
                        "value_amount": None if value is None else D(value),
                        "source_ref": f"xero:Reports/ProfitAndLoss#row={row_index}&col={column_index}"})
    return key, out


def build_store(tmp_path) -> SnapshotStore:
    store = SnapshotStore(tmp_path / "data")
    tb_params = {"as_of": AS_OF.isoformat(), "accounting_method": "Accrual"}

    us_master = [_master_row(US, "quickbooks", a[0], a[1], a[2], {"Id": a[0], "Name": a[2], "FullyQualifiedName": a[2],
                                                                 "AccountType": a[3], "Classification": a[4],
                                                                 "Active": True}) for a in US_ACCOUNTS]
    store.write(US, "master_data", to_table("master_data", us_master), {"entity": "Account"}, partition="Account")
    store.write(US, "trial_balance", to_table("trial_balance", [_tb_row(US, "quickbooks", *a, "USD")
                                                                for a in US_ACCOUNTS]), tb_params)
    _write_gl(store, US, "quickbooks", "USD", US_ACCOUNTS, US_MONTHS)

    uk_master = [_master_row(UK, "xero", a[0], a[1], a[2], {"AccountID": a[0], "Code": a[1], "Name": a[2],
                                                           "Type": a[3], "Class": a[4], "Status": "ACTIVE"})
                 for a in UK_ACCOUNTS]
    store.write(UK, "master_data", to_table("master_data", uk_master), {"entity": "Account"}, partition="Account")
    store.write(UK, "trial_balance", to_table("trial_balance", [
        _tb_row(UK, "xero", a[0], a[1], a[2], a[3], a[4].title(), a[5], "GBP") for a in UK_ACCOUNTS]), tb_params)
    key, cells = _uk_pnl_cells()
    store.write(UK, "report_cells", to_table("report_cells", cells),
                {"report": "ProfitAndLoss", "start_date": "2026-01-01", "end_date": "2026-03-31",
                 "summarize_column_by": "Month", "accounting_method": "Accrual"}, partition=key)

    in_master = [_master_row(IN, "zoho", a[0], a[1], a[2], {"account_id": a[0], "account_code": a[1],
                                                           "account_name": a[2], "account_type": a[3],
                                                           "is_active": True}) for a in IN_ACCOUNTS]
    store.write(IN, "master_data", to_table("master_data", in_master), {"entity": "Account"}, partition="Account")
    in_tb = [_tb_row(IN, "zoho", a[0], a[1], a[2], a[3], ZOHO_CLASS[a[3]], a[5], "INR") for a in IN_ACCOUNTS]
    in_tb.append(_tb_row(IN, "zoho", "retained-earnings", None, "Retained Earnings (earlier years' profit)",
                         "equity", "Equity", -100000, "INR"))
    store.write(IN, "trial_balance", to_table("trial_balance", in_tb),
                {**tb_params, "computed_from": "general_ledger"})
    _write_gl(store, IN, "zoho", "INR", IN_ACCOUNTS, IN_MONTHS)
    return store


def new_group(store):
    return create_group(store, "Acme", [(US, "Acme US"), (UK, "Acme UK"), (IN, "Acme India")], "USD",
                        created_by=WHO, now=NOW)


def ready_group(store):
    """Group with every rule confirmed, rates entered and the two eliminations."""
    new_group(store)
    suggest_mappings(store, GROUP, now=NOW)
    set_rule(store, GROUP, US, "11", "4100", confirmed_by=WHO, reason="intercompany management fee", now=NOW)
    set_rule(store, GROUP, UK, "b-mgmt", "6900", confirmed_by=WHO, now=NOW)
    confirm_rules(store, GROUP, confirmed_by=WHO, min_confidence=0, now=NOW)
    set_fx_rates(store, GROUP, RATES, entered_by=WHO, now=NOW)
    add_elimination(store, GROUP, AS_OF, "Intercompany loan Acme US / Acme UK",
                    [EliminationLine("2400", debit=D(1200)), EliminationLine("1400", credit=D(1200))],
                    created_by=WHO, now=NOW)
    add_elimination(store, GROUP, AS_OF, "March management fee Acme US to Acme UK",
                    [EliminationLine("4100", debit=D(1200)), EliminationLine("6900", credit=D(1200))],
                    created_by=WHO, now=NOW)


@pytest.fixture
def store(tmp_path):
    return build_store(tmp_path)


def rules_by_account(store):
    return {(r.member_tenant_id, r.account_id): r for r in load_mapping(store, GROUP)}


# -- chart ------------------------------------------------------------------------------------------------


def test_default_chart_is_valid_and_covers_every_section():
    validate_chart(DEFAULT_CHART)
    assert {a.section for a in DEFAULT_CHART.accounts} == {
        "current_assets", "fixed_assets", "other_assets", "current_liabilities", "long_term_liabilities", "equity",
        "revenue", "cogs", "operating_expenses", "other_income", "other_expenses"}
    assert DEFAULT_CHART.with_role("cta").code == "3900"
    assert DEFAULT_CHART.with_role("retained_earnings").code == "3100"


def test_custom_chart_is_validated():
    bad = StandardChart("bad", (
        StandardAccount("100", "Cash", "current_assets"),
        StandardAccount("100", "Bank", "current_assets"),
        StandardAccount("200", "Sales", "revenue", classification="Asset"),
        StandardAccount("300", "Odd", "somewhere"),
        StandardAccount("400", "CTA", "current_liabilities", role="cta"),
        StandardAccount("500", "Other A", "current_assets", role="section_default"),
        StandardAccount("510", "Other B", "current_assets", role="section_default"),
        StandardAccount("600", "Thing", "equity", classification="Gain"),
    ))
    with pytest.raises(ChartError) as error:
        validate_chart(bad)
    text = "; ".join(error.value.problems)
    assert "code 100 is used more than once" in text
    assert "account 200 is Asset but section revenue holds Revenue accounts" in text
    assert "unknown section 'somewhere'" in text
    assert "role cta but is not in the equity section" in text
    assert "role section_default in section current_assets is on both 500 and 510" in text
    assert "unknown classification 'Gain'" in text
    with pytest.raises(ChartError, match="no accounts"):
        validate_chart(StandardChart("empty", ()))


def test_custom_chart_replaces_the_default_and_unknown_codes_are_flagged(store):
    ready_group(store)
    small = StandardChart("small", (
        StandardAccount("A1", "Current Assets", "current_assets", ("cash", "bank", "receivable")),
        StandardAccount("L1", "Liabilities", "current_liabilities"),
        StandardAccount("E1", "Equity", "equity", role="retained_earnings"),
        StandardAccount("E9", "Translation", "equity", role="cta"),
        StandardAccount("R1", "Revenue", "revenue"),
        StandardAccount("X1", "Expenses", "operating_expenses"),
    ))
    with pytest.raises(ChartError):
        set_chart(store, GROUP, StandardChart("broken", (StandardAccount("A1", "x", "nowhere"),)), updated_by=WHO)
    set_chart(store, GROUP, small, updated_by=WHO, now=NOW)
    assert load_chart(store, GROUP) == small
    assert load_group(store, GROUP).chart_name == "small"
    report = validate_mapping(store, GROUP, AS_OF)
    unknown = {p.rule.standard_code for p in report.problems if p.problem == "unknown_code" and p.rule}
    assert "1000" in unknown and not report.ready()
    assert {p.entry_id for p in report.problems if p.entry_id} == {"E0001", "E0002"}
    with pytest.raises(MappingIncompleteError, match="not in the chart"):
        consolidated_trial_balance(store, GROUP, AS_OF)


# -- groups -------------------------------------------------------------------------------------------------


def test_group_is_stored_under_its_own_tenant(store):
    group = new_group(store)
    assert group.group_id == GROUP and group.member_ids == [US, UK, IN]
    assert load_group(store, GROUP) == group
    assert [g.group_id for g in list_groups(store)] == [GROUP]
    assert GROUP in store.tenants()
    renamed = update_group(store, GROUP, updated_by=WHO, name="Acme Holdings", members=[US, {"tenant_id": UK}])
    assert (renamed.name, renamed.member_ids, renamed.created_by) == ("Acme Holdings", [US, UK], WHO)
    assert load_group(store, GROUP).members[1].label == UK
    with pytest.raises(ConsolidationError, match="already exists"):
        new_group(store)
    with pytest.raises(ConsolidationError, match="no data stored for qbo-999"):
        create_group(store, "Other", ["qbo-999"], "USD", created_by=WHO)
    with pytest.raises(ConsolidationError, match="three-letter"):
        create_group(store, "Other", [US], "usd", created_by=WHO)


# -- suggestions ----------------------------------------------------------------------------------------------


def test_suggestions_with_confidence_and_reason(store):
    new_group(store)
    result = suggest_mappings(store, GROUP, now=NOW)
    rules = rules_by_account(store)
    assert len(result.added) == len(rules) == len(US_ACCOUNTS) + len(UK_ACCOUNTS) + len(IN_ACCOUNTS) + 1
    assert all(r.status == "suggested" and r.confirmed_by is None for r in rules.values())

    def check(tenant, account, code, confidence):
        rule = rules[(tenant, account)]
        assert (rule.standard_code, rule.confidence) == (code, confidence), rule.reason
        return rule.reason

    reason = check(US, "35", "1000", 1.0)  # QuickBooks Bank "Checking": the name is a keyword
    assert reason == "QuickBooks type 'Bank' -> Current Assets; name matches -> 1000 Cash and Cash Equivalents"
    reason = check(US, "84", "1100", 0.95)
    assert reason.endswith("name contains 'receivable' -> 1100 Accounts Receivable; type contains 'receivable'")
    check(US, "90", "1400", 0.9)  # "Due from ..." is intercompany
    check(US, "33", "2000", 0.95)
    check(US, "2", "3200", 0.9)  # Opening Balance Equity
    check(US, "3", "3100", 1.0)
    check(US, "1", "4000", 0.9)
    check(US, "80", "5000", 1.0)
    check(US, "7", "6100", 0.9)
    assert "section default 6900" in check(US, "9", "6900", 0.5)  # Uncategorized Expense
    assert "section default 4000" in check(US, "11", "4000", 0.5)  # Management Fees (income)

    check(UK, "b-bank", "1000", 0.95)
    assert check(UK, "b-ar", "1100", 1.0).startswith("Xero type 'CURRENT' -> Current Assets; name matches")
    check(UK, "b-ic", "2400", 0.9)  # "intercompany payable" beats "payable"
    check(UK, "b-ap", "2000", 1.0)
    check(UK, "b-cap", "3000", 0.9)
    check(UK, "b-re", "3100", 1.0)
    check(UK, "b-sales", "4000", 1.0)
    check(UK, "b-wages", "6000", 0.9)
    check(UK, "b-mgmt", "6900", 0.5)

    assert check(IN, "c-bank", "1000", 0.9).endswith("account code 1000 -> 1000 Cash and Cash Equivalents; "
                                                     "type contains 'bank'")
    check(IN, "c-stock", "1200", 0.95)  # name "Inventory", type "stock"; its code 1400 is another account's
    check(IN, "c-ap", "2000", 1.0)
    assert "name contains 'gst'" in check(IN, "c-gst", "2300", 1.0)  # not 2000 for "payable": the type says tax
    check(IN, "c-cap", "3000", 1.0)
    check(IN, "retained-earnings", "3100", 0.9)
    check(IN, "c-rent", "6100", 0.9)  # "rent" in the name beats code 6000


def test_suggest_rule_falls_back_on_classification_and_type_words():
    chart = DEFAULT_CHART
    tally = SourceAccount("tally-1", "tally", "x1", None, "Bank of Baroda", "Bank Accounts", "Asset")
    found = suggest_rule(tally, chart)
    assert (found.standard_code, found.confidence) == ("1000", 0.67)  # 0.7 * 0.95, rounded half up
    assert found.reason.startswith("tally type 'Bank Accounts' unknown; Asset -> Current Assets")
    loan = SourceAccount("tally-1", "tally", "x2", None, "Term Loan HDFC", "Long Term Loans", "Liability")
    assert suggest_rule(loan, chart).standard_code == "2700"
    # the type says Revenue but the classification says Expense: the classification wins
    odd = SourceAccount("qbo-1", "quickbooks", "x3", None, "Freight", "Income", "Expense")
    assert suggest_rule(odd, chart).reason.startswith("QuickBooks type 'Income' unknown; Expense -> Expenses")
    nothing = SourceAccount("x", "other", "x4", None, "Misc", None, None)
    assert suggest_rule(nothing, chart) is None
    assert suggest_rule(SourceAccount("x", "other", "x5", None, "Accounts Receivable", None, None),
                        chart).standard_code == "1100"


def test_confirmed_rules_survive_a_new_suggestion_run(store):
    new_group(store)
    suggest_mappings(store, GROUP, now=NOW)
    manual = set_rule(store, GROUP, US, "11", "4100", confirmed_by=WHO, now=NOW)
    confirmed = confirm_rules(store, GROUP, confirmed_by=WHO, min_confidence=0.9, now=NOW)
    assert confirmed and all(r.confidence >= 0.9 for r in confirmed)
    assert all(r.confirmed_by == WHO and r.confirmed_at == NOW for r in confirmed)
    before = rules_by_account(store)
    assert before[(US, "11")] == manual and manual.status == "confirmed" and manual.source_ref == f"user:{WHO}"
    assert before[(US, "9")].status == "suggested"  # 0.5, not confirmed in bulk

    # a new account appears in QuickBooks; the next run adds a rule for it and nothing else
    _, master = store.read(US, "master_data", partition="Account")
    rows = master.to_pylist() + [_master_row(US, "quickbooks", "120", None, "Advertising",
                                             {"Id": "120", "AccountType": "Expense", "Classification": "Expense"})]
    store.write(US, "master_data", to_table("master_data", rows), {"entity": "Account"}, partition="Account")
    again = suggest_mappings(store, GROUP, now=datetime(2026, 4, 3, tzinfo=timezone.utc))
    assert [(r.account_id, r.standard_code) for r in again.added] == [("120", "6300")]
    assert again.kept == len(before)
    after = rules_by_account(store)
    assert {k: v for k, v in after.items() if k != (US, "120")} == before
    assert suggest_mappings(store, GROUP).added == []


def test_confirm_needs_a_selection(store):
    new_group(store)
    suggest_mappings(store, GROUP, now=NOW)
    with pytest.raises(MappingError, match="min_confidence"):
        confirm_rules(store, GROUP, confirmed_by=WHO)
    with pytest.raises(MappingError, match="no rule for qbo-100/nope"):
        confirm_rules(store, GROUP, confirmed_by=WHO, keys=[(US, "nope")])
    done = confirm_rules(store, GROUP, confirmed_by=WHO, keys=[(US, "9")])
    assert [(r.account_id, r.status) for r in done] == [("9", "confirmed")]


# -- validation ------------------------------------------------------------------------------------------------


def test_unmapped_accounts_and_suggestions_awaiting_confirmation(store):
    new_group(store)
    report = validate_mapping(store, GROUP, AS_OF)
    assert len(report.unmapped) == 29 and not report.ready()
    assert {(a.account.tenant_id, a.account.account_id): a.balance for a in report.unmapped}[(UK, "b-ic")] == -1000
    with pytest.raises(MappingIncompleteError, match="29 account"):
        consolidated_trial_balance(store, GROUP, AS_OF)

    suggest_mappings(store, GROUP, now=NOW)
    report = validate_mapping(store, GROUP, AS_OF)
    assert report.unmapped == [] and len(report.awaiting_confirmation) == 29
    assert report.ready(include_suggested=True) and not report.ready()
    assert {a.suggested_code for a in report.awaiting_confirmation if a.account.account_id == "35"} == {"1000"}

    missing = validate_mapping(store, GROUP, date(2026, 2, 28))
    assert len(missing.missing_data) == 3 and "no Accrual trial balance as of 2026-02-28" in missing.missing_data[0]


def test_mapping_across_classifications_needs_an_override(store):
    new_group(store)
    suggest_mappings(store, GROUP, now=NOW)
    with pytest.raises(MappingError, match="Due from Acme UK is Asset but 4100 Service Revenue is Revenue"):
        set_rule(store, GROUP, US, "90", "4100", confirmed_by=WHO)
    rule = set_rule(store, GROUP, US, "90", "4100", confirmed_by=WHO, override_cross_class=True, now=NOW)
    assert rule.cross_class_override and rule.status == "confirmed"
    assert [p for p in validate_mapping(store, GROUP, AS_OF).problems if p.problem == "cross_classification"] == []
    with pytest.raises(MappingError, match="not in the standard chart"):
        set_rule(store, GROUP, US, "90", "9999", confirmed_by=WHO)
    with pytest.raises(MappingError, match="has no account nope"):
        set_rule(store, GROUP, US, "nope", "1000", confirmed_by=WHO)

    # a rule that crosses without the override (here because the chart changed under it) is flagged
    moved = StandardChart("moved", tuple(
        StandardAccount("6900", "Other Assets", "current_assets") if a.code == "6900" else a
        for a in DEFAULT_CHART.accounts))
    set_chart(store, GROUP, moved, updated_by=WHO)
    problems = [p for p in validate_mapping(store, GROUP, AS_OF).problems if p.problem == "cross_classification"]
    assert [(p.rule.member_tenant_id, p.rule.account_id) for p in problems] == [(US, "9"), (UK, "b-mgmt")]
    assert "is Expense but maps to 6900 Other Assets (Asset) without an override" in problems[0].detail


# -- the consolidated trial balance -----------------------------------------------------------------------------


def test_consolidated_trial_balance_translates_and_balances_with_cta(store):
    ready_group(store)
    tb = consolidated_trial_balance(store, GROUP, AS_OF)
    debit, credit = tb.totals()
    assert debit == credit
    amounts = {line.code: line.amount for line in tb.lines}
    assert amounts == {
        "1000": D("23200.00"), "1100": D("5400.00"), "1200": D("2400.00"), "1400": D(0),
        "2000": D("-4260.00"), "2300": D("-600.00"), "2400": D(0),
        "3000": D("-6000.00"), "3100": D("-4640.00"), "3200": D("-6000.00"), "3900": D("200.00"),
        "4000": D("-21500.00"), "4100": D(0), "5000": D("7125.00"), "6000": D("2500.00"), "6100": D("1625.00"),
        "6900": D("550.00"),
    }
    members = {m.member.tenant_id: m for m in tb.members}
    assert (members[UK].currency, members[UK].closing_rate, members[UK].average_rate, members[UK].cta) == (
        "GBP", D("1.2"), D("1.25"), D("150.00"))
    assert (members[IN].currency, members[IN].cta) == ("INR", D("50.00"))
    assert (members[US].currency, members[US].closing_rate, members[US].cta) == ("USD", D(1), D(0))
    # each member balances on its own once its CTA is in
    for tenant in (US, UK, IN):
        assert sum((line.by_member.get(tenant, D(0)) for line in tb.lines), D(0)) == 0
    cta = tb.line("3900")
    assert cta.by_member == {UK: D("150.00"), IN: D("50.00")}
    assert {c.kind for c in cta.contributions} == {"cta"}
    assert tb.snapshots[UK] == store.latest(UK, "trial_balance").snapshot_id


def test_drill_down_to_member_accounts(store):
    ready_group(store)
    tb = consolidated_trial_balance(store, GROUP, AS_OF)
    cash = tb.line("1000")
    assert cash.by_member == {US: D("10000.00"), UK: D("7200.00"), IN: D("6000.00")}
    detail = {(c.member_tenant_id, c.account_id): c for c in cash.contributions}
    uk = detail[(UK, "b-bank")]
    assert (uk.account_name, uk.local_amount, uk.local_currency, uk.rate_type, uk.rate, uk.amount) == (
        "Business Bank Account", D("6000"), "GBP", "closing", D("1.2"), D("7200.00"))
    assert uk.source_ref == "xero:TrialBalance#b-bank"
    assert detail[(US, "35")].rate_type == "same_currency"
    other = tb.line("6900")
    assert other.by_member == {US: D("500.00"), UK: D("1250.00")} and other.eliminations == D(-1200)
    mgmt = next(c for c in other.contributions if c.account_id == "b-mgmt")
    assert (mgmt.rate_type, mgmt.rate, mgmt.amount) == ("average", D("1.25"), D("1250.00"))
    assert [c.account_id for c in other.contributions if c.kind == "elimination"] == ["E0002"]


def test_missing_rate_is_refused(store):
    ready_group(store)
    assert delete_fx_rate(store, GROUP, "INR", "USD", AVERAGE, AS_OF, JAN)
    assert delete_fx_rate(store, GROUP, "GBP", "USD", CLOSING, AS_OF)
    with pytest.raises(MissingRateError) as error:
        consolidated_trial_balance(store, GROUP, AS_OF)
    assert [m.describe() for m in error.value.missing] == [
        "closing GBP->USD rate at 2026-03-31", "average INR->USD rate for 2026-01-01..2026-03-31"]
    with pytest.raises(ConsolidationError, match="positive"):
        set_fx_rates(store, GROUP, [FxRate("GBP", "USD", CLOSING, AS_OF, D("-1"))], entered_by=WHO)
    with pytest.raises(ConsolidationError, match="average rate needs start_date"):
        set_fx_rates(store, GROUP, [FxRate("GBP", "USD", AVERAGE, AS_OF, D("1.2"))], entered_by=WHO)


def test_unconfirmed_suggestions_and_missing_trial_balances_stop_consolidation(store):
    new_group(store)
    suggest_mappings(store, GROUP, now=NOW)
    set_fx_rates(store, GROUP, RATES, entered_by=WHO, now=NOW)
    with pytest.raises(MappingIncompleteError, match="only an unconfirmed suggestion"):
        consolidated_trial_balance(store, GROUP, AS_OF)
    preview = consolidated_trial_balance(store, GROUP, AS_OF, include_suggested=True)
    assert preview.totals()[0] == preview.totals()[1]
    with pytest.raises(MissingDataError, match="qbo-100 has no Accrual trial balance as of 2026-02-28"):
        consolidated_trial_balance(store, GROUP, date(2026, 2, 28), include_suggested=True)


# -- eliminations ---------------------------------------------------------------------------------------------------


def test_eliminations_are_balanced_and_shown_apart(store):
    ready_group(store)
    with pytest.raises(ConsolidationError, match="does not balance"):
        add_elimination(store, GROUP, AS_OF, "bad", [EliminationLine("2400", debit=D(10)),
                                                     EliminationLine("1400", credit=D(9))], created_by=WHO)
    with pytest.raises(ConsolidationError, match="not in the standard chart"):
        add_elimination(store, GROUP, AS_OF, "bad", [EliminationLine("2400", debit=D(10)),
                                                     EliminationLine("1499", credit=D(10))], created_by=WHO)
    with pytest.raises(ConsolidationError, match="a debit or a credit"):
        add_elimination(store, GROUP, AS_OF, "bad", [EliminationLine("2400", debit=D(10), credit=D(10)),
                                                     EliminationLine("1400", credit=D(10))], created_by=WHO)
    entries = load_eliminations(store, GROUP)
    assert [(e.entry_id, e.currency, len(e.lines)) for e in entries] == [("E0001", "USD", 2), ("E0002", "USD", 2)]

    tb = consolidated_trial_balance(store, GROUP, AS_OF)
    receivable = tb.line("1400")
    assert (receivable.by_member, receivable.eliminations, receivable.amount) == ({US: D("1200.00")}, D(-1200), 0)
    assert tb.line("2400").eliminations == D(1200)

    # an entry after the date is left out; P&L lines from an earlier year go to retained earnings
    add_elimination(store, GROUP, date(2026, 4, 30), "April", [EliminationLine("2400", debit=D(5)),
                                                               EliminationLine("1400", credit=D(5))], created_by=WHO)
    add_elimination(store, GROUP, date(2025, 12, 31), "2025 fee", [EliminationLine("4100", debit=D(300)),
                                                                   EliminationLine("6900", credit=D(300))],
                    created_by=WHO)
    tb = consolidated_trial_balance(store, GROUP, AS_OF)
    assert tb.line("1400").eliminations == D(-1200)
    assert tb.line("3100").eliminations == 0  # the 2025 debit and credit both land there
    assert [c.account_id for c in tb.line("3100").contributions if c.kind == "elimination"] == ["E0004", "E0004"]
    assert tb.totals()[0] == tb.totals()[1]


# -- P&L by month and the reports ------------------------------------------------------------------------------------


def test_profit_and_loss_by_month(store):
    ready_group(store)
    pnl = consolidated_profit_and_loss(store, GROUP, JAN, AS_OF)
    assert pnl.sources[(UK, "2026-03")].startswith("report_cells:")
    assert pnl.sources[(US, "2026-03")].startswith("general_ledger:")
    assert pnl.by_month["4000"] == [D("-6900.00"), D("-7375.00"), D("-7200.00")]
    assert pnl.by_member["4000"] == {US: D("-9000.00"), UK: D("-7500.00"), IN: D("-4975.00")}
    assert pnl.by_month["4100"] == [0, 0, 0] and pnl.eliminations["4100"] == D(1200)
    assert pnl.by_month["6100"] == [D("495.00"), D("487.50"), D("640.00")]
    for code, months in pnl.by_month.items():
        members = sum(pnl.by_member.get(code, {}).values(), D(0))
        assert sum(months, D(0)) == members + pnl.eliminations.get(code, D(0)), code
    uk_wages = [c for _, c in pnl.detail["6000"] if c.member_tenant_id == UK]
    assert [(c.local_amount, c.rate, c.amount) for c in uk_wages] == [
        (D(700), D("1.3"), D("910.00")), (D(700), D("1.25"), D("875.00")), (D(600), D("1.2"), D("720.00"))]
    with pytest.raises(ConsolidationError, match="whole months"):
        consolidated_profit_and_loss(store, GROUP, date(2026, 1, 15), AS_OF)
    with pytest.raises(MissingDataError, match="xero-uk has neither a general ledger nor a monthly Accrual P&L "
                                               "for 2025-12"):
        consolidated_profit_and_loss(store, GROUP, date(2025, 12, 1), AS_OF)
    delete_fx_rate(store, GROUP, "GBP", "USD", AVERAGE, date(2026, 2, 28), FEB)
    with pytest.raises(MissingRateError, match="average GBP->USD rate for 2026-02-01..2026-02-28"):
        consolidated_profit_and_loss(store, GROUP, JAN, AS_OF)


def test_profit_and_loss_needs_rules_for_accounts_that_moved_and_reversed(store):
    ready_group(store)
    suspense = ("99", None, "Suspense", "Expense", "Expense", 0)
    for month, amount in ((JAN, 100), (FEB, -100)):
        partition = f"Accrual.{month:%Y-%m}"
        _, stored = store.read(US, "general_ledger", partition=partition)
        extra = _gl_rows(US, "quickbooks", "USD", [US_ACCOUNTS[0], suspense], {"99": (amount, amount, 0)}, month)
        store.write(US, "general_ledger", to_table("general_ledger", stored.to_pylist() + extra), {"extra": 1},
                    partition=partition)
    with pytest.raises(MappingIncompleteError, match="qbo-100/Suspense") as error:
        consolidated_profit_and_loss(store, GROUP, JAN, AS_OF)
    assert [a.balance for a in error.value.report.unmapped] == [0]  # moved in January, reversed in February


def cell(rows, label, column_key):
    found = [r for r in rows if r["row_label"] == label and r["column_key"] == column_key]
    assert len(found) == 1, (label, column_key, found)
    return found[0]["value_amount"]


def test_reports_are_stored_as_report_cells(store):
    ready_group(store)
    result = write_consolidation(store, GROUP, JAN, AS_OF)
    assert result["trial_balance"][1] and result["reports"]["ProfitAndLoss"][1]
    assert write_consolidation(store, GROUP, JAN, AS_OF)["reports"]["BalanceSheet"][1] is False  # unchanged

    tb_rows = store.sql(GROUP, "SELECT account_id, debit, credit, source_system FROM trial_balance").to_pylist()
    assert {r["source_system"] for r in tb_rows} == {"consolidation"}
    assert sum(r["debit"] for r in tb_rows) == sum(r["credit"] for r in tb_rows)
    detail = store.sql(GROUP, "SELECT * FROM consolidation_detail WHERE standard_code = '6900' "
                              "ORDER BY contributor, account_id").to_pylist()
    assert [(r["contributor"], r["member_tenant_id"], r["account_id"], r["local_amount"], r["amount"])
            for r in detail] == [("elimination", None, "E0002", D(-1200), D(-1200)),
                                 ("member", US, "9", D(500), D(500)),
                                 ("member", UK, "b-mgmt", D(1000), D(1250))]

    pnl = store.sql(GROUP, "SELECT * FROM report_cells WHERE report_name = 'ProfitAndLoss'").to_pylist()
    titles = sorted({(r["column_index"], r["column_title"]) for r in pnl})
    assert [t for _, t in titles] == ["Jan 2026", "Feb 2026", "Mar 2026", "Acme US", "Acme UK", "Acme India",
                                      "Eliminations", "Total"]
    assert cell(pnl, "Sales Revenue", "2026-01") == D(6900)
    assert cell(pnl, "Sales Revenue", "total") == D(21475)
    assert cell(pnl, "Service Revenue", US) == D(1200)
    assert cell(pnl, "Service Revenue", "eliminations") == D(-1200)
    assert cell(pnl, "Service Revenue", "total") == 0
    assert cell(pnl, "Gross Profit", "total") == D(21475 - 7105)
    assert cell(pnl, "Net Income", "total") == D("9742.50")
    assert cell(pnl, "Net Income", "2026-03") == D(7200 - 2700 - 720 - 640 - 500)
    net = {r["column_key"]: r["value_amount"] for r in pnl if r["row_label"] == "Net Income"}
    assert sum(net[k] for k in ("2026-01", "2026-02", "2026-03")) == net["total"]
    assert net[US] + net[UK] + net[IN] + net["eliminations"] == net["total"]
    sections = {r["row_path"] for r in pnl if r["row_kind"] == "data"}
    assert sections == {"Income", "Cost of Goods Sold", "Expenses"}
    assert {r["source_system"] for r in pnl} == {"consolidation"}

    bs = store.sql(GROUP, "SELECT * FROM report_cells WHERE report_name = 'BalanceSheet'").to_pylist()
    for column in (US, UK, IN, "eliminations", "total"):
        assert cell(bs, "Total Assets", column) == cell(bs, "Total Liabilities and Equity", column), column
    assert cell(bs, "Total Assets", "total") == D(31000)
    assert cell(bs, "Currency Translation Adjustment", "total") == D(-200)
    assert cell(bs, "Currency Translation Adjustment", UK) == D(-150)
    assert cell(bs, "Net Income", "total") == D(9700)
    assert cell(bs, "Intercompany Receivable", "eliminations") == D(-1200)
    assert {r["row_path"] for r in bs if r["row_label"] == "Accounts Payable"} == {
        "Liabilities and Equity > Liabilities > Current Liabilities"}
