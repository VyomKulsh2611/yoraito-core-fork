from datetime import date
from decimal import Decimal

import pytest

from yoraito_core.connectors.writes import (
    Expense,
    ExpenseLine,
    JournalEntry,
    JournalLine,
    WriteNotSupported,
    expense_payload,
    journal_payload,
)
from yoraito_core.ratelimit import RateLimiter


class Vault:
    def access_token(self, key):
        return "token"

    def invalidate_access(self, key):
        pass


class Response:
    def __init__(self, status=200, body=None, content=True, headers=None):
        self.status_code = status
        self._body = body or {}
        self.content = content if isinstance(content, bytes) else (b"{}" if content else b"")
        self.headers = headers or {}
        self.reason_phrase = "OK"

    def json(self):
        return self._body


class Http:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return self.response


def limiter():
    return RateLimiter(per_minute=10000, per_second=10000)


def entry():
    return JournalEntry(date(2026, 10, 31), [
        JournalLine("1000", debit=Decimal("100.00"), description="cash"),
        JournalLine("4000", credit=Decimal("100.00"), description="revenue"),
    ], memo="October", reference="JE-1")


def test_journal_validation():
    with pytest.raises(ValueError):
        JournalLine("1000", debit=Decimal("1"), credit=Decimal("1"))
    with pytest.raises(ValueError):
        JournalEntry(date(2026, 1, 1), [JournalLine("1", debit=Decimal("1"))]).validate()
    with pytest.raises(ValueError):
        JournalEntry(date(2026, 1, 1), [JournalLine("1", debit=Decimal("1")),
                                        JournalLine("2", credit=Decimal("2"))]).validate()


def test_journal_payloads():
    qbo = journal_payload("quickbooks", entry())
    assert qbo["Line"][0]["JournalEntryLineDetail"]["PostingType"] == "Debit"
    assert qbo["Line"][1]["JournalEntryLineDetail"]["PostingType"] == "Credit"
    xero = journal_payload("xero", entry())
    assert xero["ManualJournals"][0]["JournalLines"][0]["LineAmount"] == "100.00"
    zoho = journal_payload("zoho", entry())
    assert zoho["line_items"][0]["debit_or_credit"] == "debit"
    with pytest.raises(WriteNotSupported):
        journal_payload("unknown", entry())


def test_expense_payloads():
    expense = Expense(date(2026, 10, 31), "Acme", [ExpenseLine(Decimal("50.00"), "5000", "travel")],
                      payment_account="1010", memo="trip")
    qbo = expense_payload("quickbooks", expense)
    assert qbo["AccountRef"]["value"] == "1010"
    assert qbo["Line"][0]["Amount"] == "50.00"
    xero = expense_payload("xero", expense)
    assert xero["BankTransactions"][0]["Type"] == "SPEND"
    zoho = expense_payload("zoho", expense)
    assert zoho["amount"] == "50.00"
    with pytest.raises(ValueError):
        expense_payload("quickbooks", Expense(date(2026, 10, 31), "Acme", [ExpenseLine(Decimal("1"), "5000")]))
    with pytest.raises(WriteNotSupported):
        expense_payload("netsuite", expense)


def test_quickbooks_write():
    from yoraito_core.connectors.quickbooks.client import QboClient

    http = Http(Response(200, {"JournalEntry": {"Id": "9"}}))
    client = QboClient("123", Vault(), http, limiter=limiter())
    result = client.create_journal_entry(entry())
    assert result.id == "9" and result.ok
    method, url, kwargs = http.calls[-1]
    assert method == "POST" and url.endswith("/v3/company/123/journalentry")
    assert kwargs["json"]["Line"][0]["JournalEntryLineDetail"]["AccountRef"]["value"] == "1000"


def test_xero_write():
    from yoraito_core.connectors.xero.client import XeroClient

    http = Http(Response(200, {"ManualJournals": [{"ManualJournalID": "mj1"}]}))
    client = XeroClient("tenant", "auth", Vault(), http, limiter=limiter())
    result = client.create_manual_journal(entry(), idempotency_key="key-1")
    assert result.id == "mj1"
    method, url, kwargs = http.calls[-1]
    assert url.endswith("/ManualJournals")
    assert kwargs["headers"]["Idempotency-Key"] == "key-1"


def test_zoho_write():
    from yoraito_core.connectors.zoho.client import ZohoClient

    http = Http(Response(200, {"code": 0, "journal": {"journal_id": "j1"}}))
    client = ZohoClient("org", "auth", Vault(), http, limiter=limiter())
    result = client.create_journal(entry())
    assert result.id == "j1"
    method, url, kwargs = http.calls[-1]
    assert url.endswith("/journals")
    assert kwargs["params"]["organization_id"] == "org"


def test_netsuite_write():
    from yoraito_core.connectors.netsuite.client import NetSuiteClient

    http = Http(Response(200, {"id": "55"}))
    client = NetSuiteClient("123456", Vault(), http, limiter=limiter())
    result = client.create_journal_entry(entry())
    assert result.id == "55"
    method, url, kwargs = http.calls[-1]
    assert "/services/rest/record/v1/journalEntry" in url
    assert kwargs["json"]["line"]["items"][0]["account"]["id"] == "1000"


def test_sage_write():
    from yoraito_core.connectors.sage.client import SageClient

    http = Http(Response(201, {"id": "s1"}))
    client = SageClient("biz", "auth", Vault(), http, limiter=limiter())
    result = client.create_journal_entry(entry())
    assert result.id == "s1"
    method, url, kwargs = http.calls[-1]
    assert url.endswith("/journal_entries")
    assert kwargs["headers"]["X-Business"] == "biz"


class TallyHttp:
    def __init__(self):
        self.body = ""

    def post(self, url, content=None, timeout=None, headers=None):
        self.body = content.decode("utf-16-le") if isinstance(content, bytes) else str(content)
        return Response(200, content=b"<ENVELOPE><CREATED>1</CREATED><ERRORS>0</ERRORS><LASTVCHID>7</LASTVCHID></ENVELOPE>")


def test_tally_journal_and_expense():
    from yoraito_core.connectors.tally.client import TallyClient

    http = TallyHttp()
    client = TallyClient("Acme", http=http)
    result = client.create_journal_entry(entry())
    assert result.ok is True and result.id == "7"
    assert "VOUCHER" in http.body and "Journal" in http.body

    expense = Expense(date(2026, 10, 31), "Acme", [ExpenseLine(Decimal("50"), "5000")],
                      payment_account="Bank", memo="trip")
    result = client.create_expense(expense)
    assert result.ok is True
    assert "Payment" in http.body


def test_dry_run_does_not_send():
    from yoraito_core.connectors.quickbooks.client import QboClient
    from yoraito_core.connectors.tally.client import TallyClient

    http = Http(Response(200, {"JournalEntry": {"Id": "9"}}))
    client = QboClient("123", Vault(), http, limiter=limiter())
    result = client.create_journal_entry(entry(), dry_run=True, idempotency_key="k1")
    assert result.dry_run and result.ok
    assert http.calls == []

    class NoSend:
        def post(self, *args, **kwargs):
            raise AssertionError("must not send on dry run")

    tally = TallyClient("Acme", http=NoSend())
    result = tally.create_journal_entry(entry(), dry_run=True)
    assert result.dry_run is True and "VOUCHER" in result.raw["xml"]
