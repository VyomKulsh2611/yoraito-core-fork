"""Business Central connector against a fake Business Central that answers in the shapes API v2.0 documents
(resource pages for company, companyInformation, account, accountingPeriod and generalLedgerEntry, the endpoints
page for the base URL and the service-to-service authentication page for the token request; Microsoft Learn,
checked 14 Dec 2026)."""

from datetime import date, datetime, timezone
from decimal import Decimal

import httpx
import pytest

from yoraito_core.connectors.base import Connector, FullSyncRequired
from yoraito_core.connectors.businesscentral import (
    BusinessCentralApp, BusinessCentralAuth, BusinessCentralAuthError, BusinessCentralClient,
    BusinessCentralConnector, BusinessCentralNotPermitted, FakeBusinessCentral, account_info, api_base, companies,
    load_app, save_app, tenant_id_for, token_url,
)
from yoraito_core.ratelimit import RateLimiter
from yoraito_core.secretstore import MemorySecretStore
from yoraito_core.storage import SnapshotStore

TENANT = "contoso.onmicrosoft.com"
FAST = RateLimiter(per_minute=100_000, per_second=100_000)

ROWS = [  # a Navision-style export: signed amounts, debit positive
    {"posting_date": "2025-06-30", "document_number": "OPEN-1", "account_number": "10100", "description": "Opening cash", "amount": 10000},
    {"posting_date": "2025-06-30", "document_number": "OPEN-1", "account_number": "30100", "description": "Opening equity", "amount": -10000},
    {"posting_date": "2026-09-15", "document_number": "SI-1001", "account_number": "11000", "description": "Landing fees September", "amount": 2400},
    {"posting_date": "2026-09-15", "document_number": "SI-1001", "account_number": "40100", "description": "Landing fees September", "amount": -2400},
    {"posting_date": "2026-10-05", "document_number": "PI-2001", "account_number": "71005", "description": "Security services October", "amount": 900},
    {"posting_date": "2026-10-05", "document_number": "PI-2001", "account_number": "20100", "description": "Security services October", "amount": -900},
    {"posting_date": "2026-10-20", "document_number": "CR-3001", "account_number": "10100", "description": "Receipt landing fees", "amount": 2400},
    {"posting_date": "2026-10-20", "document_number": "CR-3001", "account_number": "11000", "description": "Receipt landing fees", "amount": -2400},
]
NAMES = {"10100": "Operating bank", "11000": "Trade receivables", "20100": "Trade payables", "30100": "Share capital",
         "40100": "Aeronautical revenue", "71005": "Contracted services"}


@pytest.fixture
def fake():
    f = FakeBusinessCentral(tenant=TENANT, page_size=3)  # small pages so paging is exercised
    f.company_id = f.add_company_from_rows("Airport Demo Ltd.", ROWS, account_names=NAMES, currency="CAD",
                                           fiscal_year_start="2026-01-01")
    return f


@pytest.fixture
def http(fake):
    return httpx.Client(transport=fake.transport())


@pytest.fixture
def auth(http):
    secrets = MemorySecretStore()
    save_app(secrets, BusinessCentralApp(TENANT, "fake-client", "fake-secret"))
    return BusinessCentralAuth(secrets, http)


@pytest.fixture
def connector(fake, auth, http):
    client = BusinessCentralClient(TENANT, "production", fake.company_id, auth, http, limiter=FAST, sleep=lambda s: None)
    return BusinessCentralConnector(client)


@pytest.fixture
def store(tmp_path):
    return SnapshotStore(tmp_path / "storage")


def test_urls_and_app_storage():
    assert api_base(TENANT, "sandbox") == f"https://api.businesscentral.dynamics.com/v2.0/{TENANT}/sandbox/api/v2.0"
    assert token_url(TENANT) == f"https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/token"
    secrets = MemorySecretStore()
    assert load_app(secrets, TENANT) is None
    save_app(secrets, BusinessCentralApp(TENANT, "id", "secret"))
    assert load_app(secrets, TENANT) == BusinessCentralApp(TENANT, "id", "secret")
    with pytest.raises(ValueError):
        token_url("")


def test_token_is_cached_and_a_wrong_secret_is_refused(fake, http):
    secrets = MemorySecretStore()
    save_app(secrets, BusinessCentralApp(TENANT, "fake-client", "fake-secret"))
    auth = BusinessCentralAuth(secrets, http)
    assert auth.access_token(TENANT) == "fake-token"
    auth.access_token(TENANT)
    assert sum("login.microsoftonline.com" in u for u in fake.requests) == 1
    save_app(secrets, BusinessCentralApp(TENANT, "fake-client", "wrong"))
    auth.invalidate_access(TENANT)
    with pytest.raises(BusinessCentralAuthError, match="AADSTS7000215"):
        auth.access_token(TENANT)
    with pytest.raises(BusinessCentralAuthError, match="no Business Central app"):
        BusinessCentralAuth(MemorySecretStore(), http).access_token(TENANT)


def test_companies_and_paging(fake, auth, http, connector):
    listed = companies(TENANT, "production", auth, http, limiter=FAST)
    assert [c["name"] for c in listed] == ["Airport Demo Ltd."]
    entries = connector.client.all("generalLedgerEntries")
    assert len(entries) == len(ROWS)
    assert any("skiptoken" in u for u in fake.requests), "pages were followed through @odata.nextLink"


def test_account_info_maps_categories():
    bank = account_info({"id": "a", "number": "10100", "displayName": "Bank", "category": "Assets", "subCategory": "Cash"})
    assert (bank["classification"], bank["bs_section"]) == ("Asset", ("Assets", "Current Assets"))
    cogs = account_info({"id": "b", "number": "50100", "displayName": "Fuel", "category": "CostOfGoodsSold"})
    assert (cogs["classification"], cogs["pnl_section"], cogs["bs_section"]) == ("Expense", "Cost of Goods Sold", None)
    loan = account_info({"id": "c", "number": "25000", "category": "Liabilities", "subCategory": "Long Term Liabilities"})
    assert loan["bs_section"][-1] == "Long-Term Liabilities" and loan["name"] == "25000"


def test_pull_all_writes_ledger_trial_balance_and_reports(connector, store):
    assert isinstance(connector, Connector)
    result = connector.pull_all(store, date(2026, 1, 1), date(2026, 10, 31))
    assert result["settings"].name == "Airport Demo Ltd." and result["settings"].home_currency == "CAD"
    assert "Accrual.2025-06" in result["general_ledger"], "a full sync reads history before the start"
    tenant = tenant_id_for(connector.account_id)
    gl = store.sql(tenant, "SELECT * FROM general_ledger ORDER BY line_item_id").to_pylist()
    assert len(gl) == len(ROWS) and {r["source_system"] for r in gl} == {"businesscentral"}
    first = gl[0]
    assert first["transaction_id"] == "OPEN-1@2025-06-30" and first["account_name"] == "Operating bank"
    assert first["debit"] == Decimal("10000") and first["credit"] == 0
    tb = store.sql(tenant, "SELECT * FROM trial_balance").to_pylist()
    debit, credit = sum(r["debit"] for r in tb), sum(r["credit"] for r in tb)
    assert debit == credit
    by_code = {r["account_code"]: r for r in tb}
    assert by_code["10100"]["debit"] == Decimal("12400") and by_code["20100"]["credit"] == Decimal("900")
    assert {r["source_system"] for r in tb} == {"businesscentral"}
    assert all(r["source_ref"].startswith("businesscentral:") for r in tb)
    cells = store.sql(tenant, "SELECT DISTINCT source_system FROM report_cells").to_pylist()
    assert cells == [{"source_system": "businesscentral"}]
    assert any("budget" in n for n in result["notes"])


def test_cash_basis_is_refused(connector, store):
    with pytest.raises(ValueError, match="accrual"):
        connector.pull_general_ledger(store, date(2026, 1, 1), date(2026, 10, 31), basis="Cash")


def test_changed_months_and_recent_pull(fake, connector, store):
    with pytest.raises(FullSyncRequired):
        connector.changed_months(store, datetime(2026, 10, 1, tzinfo=timezone.utc), datetime(2026, 11, 1, tzinfo=timezone.utc))
    connector.pull_all(store, date(2026, 1, 1), date(2026, 10, 31))
    months = connector.changed_months(store, datetime(2026, 10, 10, tzinfo=timezone.utc),
                                      datetime(2026, 11, 1, tzinfo=timezone.utc))
    assert months == {"2026-10"}
    result = connector.pull_recent(store, months, date(2026, 1, 1), date(2026, 10, 31), date(2026, 10, 31))
    assert list(result["general_ledger"]) == ["Accrual.2026-10"]


def test_permission_error_is_typed(fake, auth, http):
    def deny(request):
        if request.url.host == "login.microsoftonline.com":
            return fake.handle(request)
        return httpx.Response(403, json={"error": {"code": "Authorization_InsufficientPermissions",
                                                   "message": "You do not have the following permissions on "
                                                              "TableData G/L Entry: Read"}})
    client = BusinessCentralClient(TENANT, "production", fake.company_id, auth, httpx.Client(transport=httpx.MockTransport(deny)),
                                   limiter=FAST, sleep=lambda s: None)
    with pytest.raises(BusinessCentralNotPermitted, match="G/L Entry"):
        client.all("generalLedgerEntries")


def test_429_is_retried_with_retry_after(fake, auth):
    calls = {"n": 0}
    def flaky(request):
        if request.url.host != "login.microsoftonline.com" and calls["n"] == 0:
            calls["n"] += 1
            return httpx.Response(429, headers={"Retry-After": "3"}, json={"error": {"code": "TooManyRequests", "message": "slow down"}})
        return fake.handle(request)
    slept = []
    client = BusinessCentralClient(TENANT, "production", fake.company_id, auth, httpx.Client(transport=httpx.MockTransport(flaky)),
                                   limiter=FAST, sleep=slept.append)
    assert len(client.all("accounts")) == len(NAMES)
    assert slept == [3.0]
