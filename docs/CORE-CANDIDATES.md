# Core candidates: a full scan

Date: 22 November 2026. Scope: every repository in the YoraitoAI organisation, with a deep pass on
`endgame` and the local-first tools. The question is narrow: what else belongs in core, and what
must stay out.

Core today: storage, ledger, money, paths, secretstore, install key, local API guard, rate limit,
OAuth, six connectors, the hosted exchange, consolidation, MCP, evidence, sign-off, matching, audit
and policy.

## How to read this

- **Tier 1**: move next. Small, no product vocabulary, at least two consumers, low dependency cost.
- **Tier 2**: fold into an existing core module. The design is already in endgame; port the rules,
  not the TypeScript.
- **Tier 3**: do not move. Server-specific, product-specific, or a framework we should not own.

## Tier 1: move next

### 1. Period and calendar (`yoraito_core.period`)  SHIPPED

Source: `agents/src/services/period_bounds.py` (194), `agents/src/ingest/period_scope.py`,
`backend/src/services/fiscalCalendar.ts` (218), `closeCalendarPure.ts` (158).

Every finance tool needs the same things: parse a period key, validate a fiscal year, know whether a
day is a working day, add working days, resolve a due date from a period end, and apply holidays.
Endgame already has all of it in two places, Python and TypeScript, and the tools reimplement
fragments.

Ship: `Period` parsing, fiscal-year validation, working-day math, due-date resolution, holiday
parsing. No dependencies.

### 2. Redaction (`yoraito_core.redact`)  SHIPPED

Source: `agents/src/services/runlog_redact.py` (388), `error_sanitizer.py` (67).

Redaction is used by the run log, the AI audit, the MCP audit and evidence packs. Today each writes
its own rules. The endgame version is the most complete: secret and PII patterns, structured
redaction, a shape-only mode that keeps the structure but not the values, and per-field policy.

Ship: `redact_text`, `redact_payload`, `redact_content`, and a policy object. No dependencies.

### 3. Trace context (`yoraito_core.trace`)  SHIPPED

Source: `agents/src/config/trace_context.py` (168), `backend/src/lib/traceContext.ts`.

A trace id that follows a request through the agent, the tool and the audit log is needed by every
tool and by the hosted exchange. Small, generic, and currently copied.

Ship: `new_trace_id`, `bind_trace_id`, `use_trace_id`, `outbound_headers`, ASGI middleware.

### 4. Network guard (`yoraito_core.netguard`)  SHIPPED

Source: `backend/src/services/ssrfGuardPure.ts` (122), `backend/src/lib/ssrfGuard.ts`.

Connectors, the local API, webhooks and external MCP servers all take URLs. The endgame guard
blocks private, link-local, loopback and cloud-metadata addresses and checks URL shape. Core has
none of this and the tools will need it before any hosted feature ships.

Ship: `check_url`, `is_blocked_ip`, `safe_get` (optional httpx extra). No dependencies for the
checks themselves.

### 5. Files and table extraction (`yoraito_core.files` extra)

Source: `agents/src/common/ingestion/table_extractor.py` (538),
`agents/src/common/extractors/bank_statement_parser.py` (700),
`pdf_document_context.py`, `spreadsheet_document_context.py`.

Recon, DD, expenses and sync all read a spreadsheet, a bank statement or a PDF and all do it
differently. The endgame table extraction is the strongest: header promotion, segmented tables,
notes detection, substantial-table filtering.

Ship as an extra (`files`) with pandas, openpyxl, pdfplumber and xlrd. Keep the base install free of
them.

### 6. Excel generation (`yoraito_core.excel` extra)

Source: `agents/src/workflow/generators/excel_formula_builder.py` (503),
`agents/src/common/lib/excel_export.py`.

Reporting, recon, model and sync all write a workbook. The formula builder already writes trial
balance, P&L, balance sheet and notes sheets.

Ship as an extra with openpyxl, and a literal-cell helper for formulas that must stay text.

## Tier 2: fold into existing modules

### Evidence

Port the layout and the rules from `backend/src/services/closeAuditPackagePure.ts` (238),
`closeAuditPackageZipPure.ts`, `closeAuditPackageZipService.ts`, `closeTaskEvidence*`,
`reconAuditPackPure.ts`, `evidenceArchiveService.ts` and `auditChainService.ts` (206).

What is missing from core evidence today: the package index, the evidence links between a task and
a file, the archive rules, and the exact chain verification used by the close. The ZIP mechanics are
already in core; this is the content model on top.

### Sign-off

Port the rules from `backend/src/services/approvalSeparation.ts` (138),
`approvalsQueuePure.ts`, `closeCertificationPolicy.ts`, `closeFinalPolicy.ts`.

Core sign-off already has separation of duties and a role floor. Add the override rules, the
certification gate and the reopen-on-upstream-change rules from the close.

### Matching

Port the strategies from `agents/src/workflow/reconciliation/matching/advanced_matching_engine.py`
(1,074) into a `matching[pandas]` extra: exact, amount/date, fuzzy description, split, date variance
and composite. Also port `bankLedgerMatchPure.ts`, `match_verdict.py` (verdict scoring) and
`reconciliation_analyzer.py` (exception analytics).

Core matching covers four passes today; the endgame engine is the mature one. Do not replace core's
stdlib engine, add the dataframe strategies beside it.

### Consolidation and currency

Port `accountMappingResolverPure.ts` (84), `accountMappingSuggest.ts`, `consolidationApproval*`,
`closeCurrencyPure.ts` (60), `ledgerCurrencyBalancePure.ts` (160) and `fx_rate_lookup.py` (44).

Core consolidation has mapping and FX, but not the resolver precedence, the approval staleness rules,
the scaled `bigint` currency balances or a rate lookup with a provider interface.

### Audit

Add two checks from endgame: the silent-zero-row check in
`agents/src/pipeline/executor/output_guard.py` (76), and the period-bound SQL checks in
`agents/src/services/sql_cache_guard.py` (194). The second is a `sqlguard` concern as much as an
audit one; put the period-literal detection next to `mcp`'s read-only SQL.

### MCP and skills

`agents/src/common/mcp_server/server.py` (285) and `tools/registry.py` (104) duplicate core's MCP
scaffold. Align on one registry and one pack contract. `agents/src/workflow/skills/skill_catalog.py`
(644) and the skill router are the manifest and selection layer; a `yoraito_core.skills` manifest
schema would let `yoraito-mcp`, the agent runner and the website share one format.

### AI boundary

`ai_governance.py` (1,936) and `llm_egress_guard.py` (444) are server-specific (org policies,
budgets, per-user controls). Port only the vendor-neutral parts: a provider allowlist, a spend
budget, a redaction hook on the way out, and an audited call wrapper. Leave the org tables and the
HTTP interception behind.

### Idempotency

`agents/src/services/idempotence_check.py` (400) is about LLM tool-choice drift; that is not a core
primitive. A small `yoraito_core.idempotency` key store for connector writes and sync runs is
useful, but it is a new design, not a port.

## Tier 3: keep out

- **Tenancy, RBAC and organisation roles**: `tenant_scope.py`, `org_cache.py`, `rbacGuards.ts`,
  `accessOverviewService.ts`, `permissions/`. The local tools have no organisations. Core would
  become a server.
- **Job infrastructure**: BullMQ workers, Celery, schedulers, heavy jobs, notification outboxes.
  Framework choice, not a primitive.
- **Cloud storage and storage governance**: R2/S3 services, signed URLs, storage locations, purge
  jobs.
- **AI gateway and model catalog**: provider routing, per-org model permissions, prompt logs.
  Port the boundary rules only, not the platform.
- **Evaluation harness and fixtures**: `agents/src/eval/*` is large and tied to the agent pipeline.
  Useful, but it belongs in a test kit, not the runtime package.
- **Domain logic**: tax forms, cap table maths, QoE adjustments, invoice engine, bank formats, DD
  sector packs, Tally layouts. Product.
- **UIs and templates**: frontends, web UI, Excel add-ins, desktop shells. Already separate repos.
- **`yoraitowork`**: a general agent workspace, not finance. Keep it separate.
- **`DSWDBenchmark`, `cpa-billing-mvp`, `reedai`, `crecams`**: older or unrelated projects. Do not
  pull them into core.
- **`netsuite-relay`**: a static OAuth relay. Worth a docs template, not a module.
- **`yoraito` (paid product) and `endgame` backend**: TypeScript on Postgres. Port rules, not files.

## Duplication map

| Concern | Where it lives now | Core action |
|---|---|---|
| Period and calendar | endgame py + ts, fragments in sync/tax/captable | Tier 1 |
| Redaction | endgame runlog + error sanitizer, DD audit | Tier 1 |
| Trace id | endgame py + ts | Tier 1 |
| SSRF and URL checks | endgame backend only | Tier 1 |
| File and table parsing | endgame, recon, DD, expenses | Tier 1 extra |
| Excel output | endgame, recon, sync, reporting | Tier 1 extra |
| Evidence pack and links | endgame, recon, DD, model-diff, core | Tier 2 fold-in |
| Sign-off and separation | endgame, DD, model-diff, core | Tier 2 fold-in |
| Matching | endgame, recon, DD, core | Tier 2 fold-in |
| Account mapping and FX | endgame, core consolidation | Tier 2 fold-in |
| MCP scaffold | endgame, mcp, recon, DD, tax, captable, model-diff, core | Tier 2 align |
| Skill manifest | endgame, yoraito-mcp, website | Tier 2 align |
| OAuth and secrets | DD, tax, captable, core | Adopt core |

## Recommended next batch

1. `period`, `redact`, `trace`, `netguard`: shipped with tests.
2. `files` and `excel` extras.
3. Evidence links and the close package model, then sign-off override rules.
4. The pandas matching strategies.
5. Consolidation mapping, currency balances and FX lookup.

Rule of thumb for anything after that: if only one tool needs it, or it needs a server, it stays
where it is.
