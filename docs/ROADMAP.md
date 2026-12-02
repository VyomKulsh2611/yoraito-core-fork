# Yoraito Core roadmap: primitives, open source and reuse

The question this answers: what should be shared, where should it live, and what should we build,
wrap or simply depend on.

## Three packages, not one

1. **`yoraito-core`** (Python). Primitives every tool and every service can use: storage, periods,
   money, connectors, evidence, sign-off, matching, audit, AI runtime.
2. **`yoraito-ui`** (TypeScript). Shared front-end components: chat, evidence viewer, review grid,
   data grid, file drop, audit timeline, charts. A separate npm package, because the Python core
   must not ship JavaScript and the web apps should not copy components.
3. **Templates** (`yoraito-desktop`, `yoraito-office-addins`). Packaging, not runtime.

Do not put the UI in core. Do not put core in the UI.

## Open-source policy

- **Prefer a dependency over a copy.** Pin a range, record the licence, and update it.
- **Vendor only when** the upstream is unmaintained, we must patch it, or a licence requires it. Keep
  the patch in one file and send it upstream.
- **Dependencies stay permissive.** MIT, Apache 2.0 and BSD are fine. GPL, AGPL and SSPL stay out of
  the runtime package; core itself is AGPL-3.0-only, so use copyleft dependencies only behind an
  optional process boundary.
- **Heavy dependencies go in extras.** pandas, PDF, OCR, embeddings and provider SDKs never enter
  the default install.
- **One adapter per concern.** A provider, a queue or a vector store gets an interface in core and an
  implementation in an extra, so swapping it does not touch the product.
- **Record provenance.** `NOTICE` lists every third-party component and its licence; the SBOM is
  generated at release.

## Shipped

- [x] `storage`, `ledger`, `money`, `paths`
- [x] `secretstore`, `installkey`, `localapi`, `ratelimit`
- [x] `oauth`, six connectors, hosted exchange
- [x] `consolidation`
- [x] `mcp`: boundary, hash-chained tool audit, daemon, server scaffold
- [x] `evidence`: hash-chained manifest, ZIP, offline verifier, HMAC
- [x] `signoff`: append-only ledger, fingerprints, separation of duties
- [x] `matching`: exact, amount/date, fuzzy, split
- [x] `audit`: deterministic checks
- [x] `policy`: skill markdown to rules
- [x] `period`: fiscal periods, working days, due dates
- [x] `redact`: tokens, secrets, PII
- [x] `trace`: trace id, headers, ASGI middleware
- [x] `netguard`: URL and address checks
- [x] `skills`: manifest, loader, explainable selector
- [x] `tools`: registry, JSON schema, audited invocation

## Next: the AI runtime

- [x] `llm`: provider-agnostic client. OpenAI-compatible, Anthropic, Ollama. Retries, timeouts,
      per-provider circuit breaker, tool calling, JSON mode, usage and cost. Extra: `llm`.
      Source: `agents/src/config/llm_config.py`, `services/model_router.py`, `model_resolver.py`,
      `provider_registry.py`, `llm_cost_context.py`.
- [x] `prompts`: versioned templates, render, hash, redacted prompt log. Source:
      `common/prompts/*`, `prompt_template_loader.py`, `model_prompt_log.py`.
- [x] `agent`: a small tool-calling loop. Messages, max steps, spend budget, stop conditions,
      streaming events, trace and audit hooks. The chat orchestrator's reusable half.
- [x] `aiboundary`: provider allowlist, budget, max tokens, redaction hook, audited call wrapper,
      refusal types. Source: the vendor-neutral parts of `ai_governance.py` and `llm_egress_guard.py`.
- [x] `runlog`: JSONL event sink, redaction, digest, rotation, optional upload. Source:
      `runlog_core.py`, `runlog_redact.py`, `runlog_digest.py`, `runlog_retention.py`.
- [x] `eval`: record and replay model and tool calls, grade outputs. Test-only extra. Source:
      the record/replay parts of `agents/src/eval`.

### Chat: split, do not move

`chat_orchestrator.py` is 4,520 lines and mixes the reusable loop with product concerns. Split it:

- **Core:** `agent` loop, tool routing, skill selection, prompt rendering, budget, audit, streaming
  event shape.
- **Product:** chat store, UI, attachments, tier classification, organisation permissions, model
  catalog.

LangGraph is a fine optional adapter for complex graphs, but it should not be a mandatory dependency.

## Next: data and finance

- [x] `matching`: exact, amount/date, fuzzy, split, plus opt-in date-variance and composite passes,
      and `matching_table` for rows or a pandas DataFrame via `to_dict("records")`.
- [x] `matching_verdict`: one-sided match detection.
- [x] `matching`: reconciliation analyzer and exception aging.
- [x] `consolidation` part one: mapping precedence, currency balances, FX rates.
- [x] `fx`: rate provider interface.
- [x] `staleness`: approved set fingerprints and comparison, from `consolidationApproval*`.
- [x] `sqlguard`: read-only and period-bound SQL checks.
- [x] `audit`: silent-zero rows from `output_guard.py`.
- [x] `files` extra: table extraction from `table_extractor.py` (538), bank statement parsing from
      `bank_statement_parser.py` (700), PDF and spreadsheet contexts.
- [x] `excel` extra: workbook generation from `excel_formula_builder.py` (503), literal-cell helper.
- [x] `period`: country holidays and close calendars.

## Next: evidence and sign-off

- [x] Evidence links between a record and its support, from `closeTaskEvidence*` and
      `reconAuditPackPure.ts`.
- [x] Close package sections, links and archive validation.
- [x] Sign-off override with a reason and a manager role.
- [x] Certification gate across required stages, with reopen on change.
- [x] Core approval rules: stage roles, dual control, delegation and override. The product
      permission model stays in the product.
- [x] `signoff`: stage role matrix, delegated approval, dual control.

## Next: security and operations

- [x] `crypto`: envelope encryption with a key provider interface.
- [x] `netguard`: a guarded HTTP client that checks and resolves before every request.
- [x] `ratelimit`: a SQLite token bucket shared by process and disk.
- [x] `idempotency`: a SQLite key store for writes and runs.
- [x] Release engineering: CI, build, wheel smoke test, CycloneDX SBOM, Dependabot, release workflow.
      PyPI publication waits for the trusted publisher and a tag.

## Open-source components to adopt or wrap

| Concern | Candidate | Licence | Disposition |
|---|---|---|---|
| HTTP | httpx | BSD-3 | Already used |
| Models | openai, anthropic SDKs | Apache-2.0 / MIT | Optional extras; the base client is HTTP |
| Many providers | litellm | MIT | **Adopted** as `yoraito_core.llm_litellm`, extra `llm` |
| Schema validation | jsonschema | MIT | `tools` extra |
| Data models | pydantic | MIT | Optional extra |
| Retries | tenacity | Apache-2.0 | Optional; core has a small retry |
| Caching | diskcache | Apache-2.0 | Optional extra |
| Tokens | tiktoken | MIT | Optional extra |
| MCP | mcp | MIT | Already used |
| SQL parsing and lineage | sqlglot | MIT | **Adopted** as the optional `sqlguard` parser; lineage next |
| Vector store | chromadb | Apache-2.0 | Optional extra, not in core |
| Tables | pandas, openpyxl, xlrd | BSD / MIT | `files` extra |
| PDF | pypdf, pdfplumber, reportlab | BSD / MIT | `files` and `pdf` extras |
| OCR | pytesseract | Apache-2.0 | `ocr` extra |
| Word | python-docx | MIT | `files` extra |
| Charts | matplotlib | PSF | `charts` extra |
| Chat UI primitives | assistant-ui, @chatscope/chat-ui-kit-react | MIT | Optional for `yoraito-ui`; keep our thin components as the base |
| Agent graphs | langgraph | MIT | Optional adapter; the small loop stays the default |
| Web | starlette, uvicorn | BSD | Already optional |
| CLI | typer | MIT | Candidate for a `yoraito` CLI |
| Observability | opentelemetry-sdk | Apache-2.0 | Optional extra |
| Logging | structlog | Apache-2.0 / MIT | Optional; stdlib logging is enough |
| Tests | pytest, respx, hypothesis, freezegun | MIT / Apache | Dev only |
| API docs | mkdocs-material | MIT | Docs |

## Front-end package (`yoraito-ui`)

Components worth sharing, from `endgame/frontend` and `yoraito-site`:

- [x] Chat: message list, streaming text, tool-call cards, citation chips, stop and retry.
- [x] Evidence: manifest viewer, hash and chain status, file list, verifier result.
- [x] Review: sign-off panel, approval history, reopen banner, comment threads.
- [x] Data: virtualised grid with drill-down, column mapping table, exception triage.
- [x] Files: drop zone, parse status, schema preview, error repair.
- [x] Calendar: period selector, close calendar, working-day display.
- [x] Charts: KPI cards, variance waterfall, trend lines.
- [x] Shell: app layout, navigation, empty states, toasts.

Stack: React, TypeScript, Tailwind, Radix or shadcn, TanStack Query and Table, Recharts, zod,
react-dropzone, SheetJS and papaparse. Publish as `@yoraito/ui`, versioned independently.

## Keep out of core

- Tenancy, RBAC, organisation roles and permission catalogs.
- Job queues, schedulers, notification outboxes.
- Cloud storage governance.
- The AI gateway, model catalog and per-org model policy.
- Product chat store, tier routing, attachments, chat UI.
- Domain logic and domain prompts.
- Evaluation fixtures and product test data.

## Phases

1. **Now:** skills and tools shipped. Next `llm`, `prompts`, `agent`, `aiboundary`.
2. **Then:** `files` and `excel` extras, advanced matching, mapping and currency.
3. **Then:** evidence links and sign-off overrides.
4. **Then:** `yoraito-ui` package and the first three components (chat, evidence, review).
5. **Then:** release engineering and adoption across the 21 tools.

## Adoption

- [ ] Migrate recon and DD as the reference PRs.
- [ ] Migrate the remaining tools.
- Blocked on: PyPI trusted publishing and an npm token.

## Connector writes

- [x] Journal entries and expenses for QuickBooks, Xero, Zoho and Tally.
- [x] Journals for Sage and NetSuite; raw create/update/delete everywhere.
- [x] Dry run, idempotency keys and a capability matrix.
- [ ] Typed invoices, bills, payments, refunds and attachments.
- [ ] Plaid, Stripe, BILL, Gusto and Ramp connectors.
