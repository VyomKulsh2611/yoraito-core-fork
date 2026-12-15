"""Write-backs: what can be created, and how a journal or an expense is shaped.

Reads are provider-specific and deep; writes are narrower and more dangerous. This module keeps the
shared part honest:

- a validated journal entry and expense, independent of provider;
- a payload for each provider that supports it;
- a capability matrix, so a caller can refuse an operation instead of guessing;
- a path, so a client only has to send the request.

The provider clients expose ``create_journal_entry`` and ``create_expense`` where the matrix says
``True``, and ``post``/``put``/``delete`` for a provider-native body. Nothing posts without an
explicit call from the application, and Tally vouchers default to optional so a person there makes
them regular.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal


class WriteNotSupported(ValueError):
    pass


@dataclass
class WriteResult:
    provider: str
    operation: str
    ok: bool
    id: str | None = None
    raw: dict | None = None
    dry_run: bool = False

    def to_dict(self) -> dict:
        return {"provider": self.provider, "operation": self.operation, "ok": self.ok,
                "id": self.id, "dry_run": self.dry_run}


@dataclass(frozen=True)
class JournalLine:
    account: str
    debit: Decimal = Decimal("0")
    credit: Decimal = Decimal("0")
    description: str = ""
    tax_code: str | None = None

    def __post_init__(self) -> None:
        if (self.debit > 0) == (self.credit > 0):
            raise ValueError("a journal line needs exactly one of debit or credit")


@dataclass
class JournalEntry:
    day: date
    lines: list[JournalLine]
    memo: str = ""
    reference: str = ""
    currency: str | None = None

    def validate(self) -> None:
        if len(self.lines) < 2:
            raise ValueError("a journal entry needs at least two lines")
        debit = sum((line.debit for line in self.lines), Decimal("0"))
        credit = sum((line.credit for line in self.lines), Decimal("0"))
        if debit != credit:
            raise ValueError(f"the journal entry does not balance: debits {debit}, credits {credit}")


@dataclass(frozen=True)
class ExpenseLine:
    amount: Decimal
    account: str
    description: str = ""
    tax_code: str | None = None


@dataclass
class Expense:
    day: date
    vendor: str
    lines: list[ExpenseLine]
    payment_account: str = ""
    currency: str | None = None
    reference: str = ""
    memo: str = ""

    @property
    def total(self) -> Decimal:
        return sum((line.amount for line in self.lines), Decimal("0"))


WRITE_CAPABILITIES: dict[str, dict[str, bool]] = {
    "quickbooks": {"journal_entry": True, "expense": True, "raw": True},
    "xero": {"journal_entry": True, "expense": True, "raw": True},
    "zoho": {"journal_entry": True, "expense": True, "raw": True},
    "sage": {"journal_entry": True, "expense": False, "raw": True},
    "netsuite": {"journal_entry": True, "expense": False, "raw": True},
    "tally": {"journal_entry": True, "expense": True, "raw": True},
    # Read-only: the connector asks Business Central for read permission sets only.
    "businesscentral": {"journal_entry": False, "expense": False, "raw": False},
}


def supports(provider: str, operation: str) -> bool:
    return bool(WRITE_CAPABILITIES.get(provider, {}).get(operation))


def _iso(day: date | datetime) -> str:
    return day.isoformat()[:10]


def _amount(value: Decimal) -> str:
    return format(value, "f")


def journal_path(provider: str) -> str:
    return {
        "quickbooks": "journalentry",
        "xero": "ManualJournals",
        "zoho": "journals",
        "sage": "journal_entries",
        "netsuite": "journalEntry",
    }.get(provider) or (_ for _ in ()).throw(WriteNotSupported(f"journals are not supported for {provider}"))


def journal_payload(provider: str, entry: JournalEntry) -> dict:
    entry.validate()
    if not supports(provider, "journal_entry"):
        raise WriteNotSupported(f"journals are not supported for {provider}")
    if provider == "quickbooks":
        line = [
            {"Amount": _amount(item.debit or item.credit),
             "DetailType": "JournalEntryLineDetail",
             "JournalEntryLineDetail": {
                 "PostingType": "Debit" if item.debit else "Credit",
                 "AccountRef": {"value": item.account},
             },
             **({"Description": item.description} if item.description else {})}
            for item in entry.lines
        ]
        body = {"TxnDate": _iso(entry.day), "Line": line,
                "PrivateNote": entry.memo or entry.reference}
        if entry.reference:
            body["DocNumber"] = entry.reference
        if entry.currency:
            body["CurrencyRef"] = {"value": entry.currency}
        return body
    if provider == "xero":
        return {"ManualJournals": [{
            "Date": _iso(entry.day),
            "Narration": entry.memo or entry.reference or "Yoraito journal",
            "Status": "POSTED",
            "JournalLines": [{
                "Description": item.description or entry.memo or "",
                "LineAmount": _amount(item.debit - item.credit),
                "AccountCode": item.account,
                **({"TaxType": item.tax_code} if item.tax_code else {}),
            } for item in entry.lines],
        }]}
    if provider == "zoho":
        return {
            "journal_date": _iso(entry.day),
            "notes": entry.memo or entry.reference,
            "reference_number": entry.reference,
            "line_items": [{
                "account_id": item.account,
                "debit_or_credit": "debit" if item.debit else "credit",
                "amount": _amount(item.debit or item.credit),
                "description": item.description,
            } for item in entry.lines],
        }
    if provider == "sage":
        return {"journal_entries": [{
            "date": _iso(entry.day),
            "reference": entry.reference,
            "description": entry.memo,
            "journal_lines": [{
                "ledger_account_id": item.account,
                "debit": _amount(item.debit),
                "credit": _amount(item.credit),
                "description": item.description,
            } for item in entry.lines],
        }]}
    if provider == "netsuite":
        return {
            "tranDate": _iso(entry.day),
            "memo": entry.memo or entry.reference,
            "line": {"items": [{
                "account": {"id": item.account},
                "debit": _amount(item.debit),
                "credit": _amount(item.credit),
                "memo": item.description,
            } for item in entry.lines]},
        }
    raise WriteNotSupported(f"journals are not supported for {provider}")


def expense_path(provider: str) -> str:
    return {"quickbooks": "purchase", "xero": "BankTransactions", "zoho": "expenses"}.get(provider) or (
        _ for _ in ()).throw(WriteNotSupported(f"expenses are not supported for {provider}"))


def expense_payload(provider: str, expense: Expense) -> dict:
    if not supports(provider, "expense"):
        raise WriteNotSupported(f"expenses are not supported for {provider}")
    if not expense.lines:
        raise ValueError("an expense needs at least one line")
    if provider == "quickbooks":
        if not expense.payment_account:
            raise ValueError("QuickBooks needs the account the expense was paid from")
        return {
            "PaymentType": "Cash",
            "AccountRef": {"value": expense.payment_account},
            "EntityRef": {"value": expense.vendor},
            "TxnDate": _iso(expense.day),
            "PrivateNote": expense.memo or expense.reference,
            "Line": [{
                "Amount": _amount(line.amount),
                "DetailType": "AccountBasedExpenseLineDetail",
                "AccountBasedExpenseLineDetail": {
                    "AccountRef": {"value": line.account},
                    **({"TaxCodeRef": {"value": line.tax_code}} if line.tax_code else {}),
                },
                "Description": line.description,
            } for line in expense.lines],
        }
    if provider == "xero":
        if not expense.payment_account:
            raise ValueError("Xero needs the bank account code the expense was paid from")
        return {"BankTransactions": [{
            "Type": "SPEND",
            "Contact": {"Name": expense.vendor},
            "Date": _iso(expense.day),
            "Reference": expense.reference,
            "LineItems": [{
                "Description": line.description or expense.memo,
                "Quantity": 1,
                "UnitAmount": _amount(line.amount),
                "AccountCode": line.account,
                **({"TaxType": line.tax_code} if line.tax_code else {}),
            } for line in expense.lines],
            "BankAccount": {"Code": expense.payment_account},
            **({"CurrencyCode": expense.currency} if expense.currency else {}),
        }]}
    if provider == "zoho":
        if len(expense.lines) != 1:
            raise ValueError("the Zoho expense endpoint takes one line per request; split the expense")
        line = expense.lines[0]
        return {
            "date": _iso(expense.day),
            "amount": _amount(line.amount),
            "account_id": line.account,
            "vendor_id": expense.vendor,
            "reference_number": expense.reference,
            "description": line.description or expense.memo,
            **({"currency_code": expense.currency} if expense.currency else {}),
        }
    raise WriteNotSupported(f"expenses are not supported for {provider}")
