# Connectors: read and write coverage

Six accounting systems are connected: QuickBooks Online, Xero, Zoho Books, Sage Accounting, Oracle
NetSuite and TallyPrime. Reads are the mature path. Writes are narrower and explicit.

## Read coverage

Each connector pulls master data, the general ledger by month, trial balance, P&L, balance sheet,
AR and AP aging, and budgets where the API has them. Change data capture, paging and rate limits are
handled per provider. See the module docstrings for the details.

## Write coverage

| Provider | Journal entry | Expense | Raw create/update/delete |
|---|---|---|---|
| QuickBooks Online | Yes | Yes | Yes (`post`, `put`, `delete`) |
| Xero | Yes | Yes | Yes |
| Zoho Books | Yes | Yes, one line per request | Yes |
| Sage Accounting | Yes | No | Yes |
| NetSuite | Yes | No | Yes, the record API |
| TallyPrime | Yes, a voucher | Yes, a Payment voucher | Tally XML through `import_data` |

"Raw" means the caller supplies the provider-native body. That is how invoices, bills, payments and
anything else can be written today, before a typed helper exists.

## Typed writes

```python
from decimal import Decimal
from datetime import date
from yoraito_core.connectors.writes import Expense, ExpenseLine, JournalEntry, JournalLine

entry = JournalEntry(
    day=date(2026, 10, 31),
    memo="October close",
    reference="JE-1",
    lines=[
        JournalLine("1000", debit=Decimal("100.00")),
        JournalLine("4000", credit=Decimal("100.00")),
    ],
)

# Always try a dry run first. It returns the exact body and sends nothing.
client.create_journal_entry(entry, dry_run=True)

# Then send, with an idempotency key where the provider supports one.
client.create_journal_entry(entry, idempotency_key="oct-close-je-1")
```

`WriteResult` has `provider`, `operation`, `ok`, `id`, `raw` and `dry_run`. An `Expense` has one or
more lines, a payment account and a vendor.

## Provider notes

**QuickBooks Online.** `AccountRef.value` is the account Id, not the code. An expense is a
`Purchase` with `PaymentType: "Cash"` and the paying account. Writes send `Request-Id` when you pass
an idempotency key. The accounting scope covers writes.

**Xero.** `AccountCode` is the account code. An expense is a `BankTransactions` record of type
`SPEND` with the bank account code. Writes send `Idempotency-Key`. The app needs a write scope on
`accounting.transactions`.

**Zoho Books.** `account_id` and `vendor_id` are ids. The expense endpoint takes one line per
request; split a multi-line expense. `organization_id` is sent on every call.

**Sage Accounting.** Journal lines use `ledger_account_id`. `X-Business` selects the business.

**NetSuite.** Writes use the REST record API, not SuiteQL. `journalEntry` is the record type for a
journal. The role needs permission to create or edit that record. SuiteQL remains read-only.

**TallyPrime.** A journal is a Journal voucher and an expense is a Payment voucher. Vouchers are
`optional` by default, so a person in TallyPrime makes them regular. The import reply is read from
its counters, never from the word "error".

## Safety

- Nothing posts automatically. A write happens only when the application calls it.
- Use `dry_run=True` to inspect the exact body.
- Use an idempotency key for a retryable operation. Xero and QuickBooks accept one; the others rely
  on the caller's own key and a read-back.
- Tally vouchers stay optional unless you pass `optional=False`.
- A raw write is your body and your risk. The client adds auth, rate limiting, retries and error
  mapping, nothing else.

## Not covered yet

- Typed invoices, bills, payments, refunds, attachments and custom fields. Use a raw body.
- Payroll, banking and spend providers: Plaid, Stripe, BILL, Gusto, Ramp. Not started.
- Full endpoint parity with any provider. The matrix above is the honest scope.

## Adding a provider

1. Add a client with `get`, `post`, `put` and `delete`, reusing `RateLimiter`.
2. Map the provider's journal, expense and document shapes in `connectors/writes.py`.
3. Add the provider to `WRITE_CAPABILITIES` with the operations you actually tested.
4. Add a mocked request test for each operation and one dry run.
5. Record the scopes and the id rules in this file.
