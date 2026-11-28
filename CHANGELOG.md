# Changelog

## 0.2.0

The first release intended for adoption. It adds the primitives the tools and the services were
each reimplementing, with tests and a documented extension point for each.

### Evidence and control

- Evidence packs: hash-chained manifest, ZIP, offline verifier, optional HMAC, links.
- Close packages: sections, files, records, archive validation.
- Sign-off: fingerprints, separation of duties, configurable roles, dual control, delegation, override, gate.
- Approved-set staleness with canonical fingerprints.

### Reconciliation and data

- Matching: exact, amount/date, fuzzy, split, opt-in date variance and composite.
- Matching by arbitrary fields, with separate left and right getters.
- Match-claim verdict and exception aging.
- Audit checks with a plugin registry and silent-zero detection.
- Currency, scaled integers, FX with a rate provider, account mapping, SQL guard.

### Time and files

- Periods: monthly, weekly and 4-4-5.
- Close calendars and country holidays.
- CSV, TSV, XLSX and PDF reading with table options and a reader registry.
- Workbook writing.

### AI runtime

- Provider-agnostic LLM client and an optional LiteLLM adapter.
- AI boundary: allowlists, token and spend ceilings, redaction.
- Versioned prompt templates and a redacted prompt log.
- Tool-calling agent with events, skills and budgets.
- Tool registry with JSON schemas, validation, side-effect gating and MCP registration.
- Run log and a record/replay evaluation harness.

### Operations

- Trace context, network guard with a guarded HTTP client.
- Shared SQLite token bucket and idempotency store.
- Envelope encryption with a key provider.

### Earlier

- Connector writes: journal entries and expenses for QuickBooks, Xero, Zoho and Tally; journals for
  Sage and NetSuite; raw create/update/delete for every connector; dry run and idempotency keys.
- `LLM.get_llm_call()` and `get_json_call()` for a simple system/user callable.
- Storage, ledger, money, paths, secrets, local API guard, OAuth, six connectors, consolidation, MCP.
