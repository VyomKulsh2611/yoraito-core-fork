# Adopting Yoraito Core

Core 0.2.0, commit `8586c6a`. This is the working list for moving the shared parts of the tools
into core. It is written for the person doing the cleanup, one repository at a time.

## Three rules

1. **Two consumers, no product vocabulary.** A module moves to core only when at least two tools
   need it and it contains no product-specific words such as "invoice", "QoE" or "cap table".
2. **Pin the commit.** Every tool depends on a specific core commit, as `yoraito-sync` already does.
   Bumping core is a deliberate PR, not a floating branch.
3. **Keep the base install light.** Anything that pulls pandas, FastAPI, OCR, PDF parsing or a
   fuzzy-matching library goes behind an extra, never in the default dependencies.

## Who owns what

Taken from the last real commit on each repository, not the docs commit.

| Repo | Owner |
|---|---|
| `core`, `sync`, `mcp`, `captable` | Vyom |
| `recon`, `model-diff` | Neeraj |
| `dd`, `expenses` | Mayank / mac146 |
| `tax` | Vikash |
| `evidence`, `covenant`, `lineage`, `reporting`, `model`, `payables`, `revenue`, `billing`, `cre`, `spend` | unassigned |

## What is new in core

| Module | What it gives you |
|---|---|
| `yoraito_core.evidence` | A hash-chained manifest, a ZIP pack, an offline verifier, optional HMAC signature |
| `yoraito_core.signoff` | An append-only sign-off ledger with stage fingerprints, separation of duties and a role floor |
| `yoraito_core.matching` | Exact, amount-date, fuzzy and split matching with a reason and an exception list |
| `yoraito_core.audit` | Deterministic checks on rows, with reject and flag severities |
| `yoraito_core.policy` | Parse a skill's markdown into classification rules, actions, validation rules and an output schema |
| `yoraito_core.period` | Period keys, fiscal years, working days, holidays and due dates |
| `yoraito_core.redact` | Token, secret and PII redaction for logs, prompts and evidence |
| `yoraito_core.trace` | Trace id in a context variable, outbound headers, ASGI middleware |
| `yoraito_core.netguard` | URL and address checks for connectors, webhooks and the local API |
| `yoraito_core.skills` | Skill manifests, loader and explainable selector |
| `yoraito_core.tools` | Tool registry, JSON schemas, validation and audited invocation |
| `yoraito_core.matching_table` | Build matching records from rows or a DataFrame via `to_dict` |
| `yoraito_core.matching_fields` | Match any two record sets by named fields and custom scorers |
| `yoraito_core.matching_verdict` | Detect rows marked matched that only carry one side |
| `yoraito_core.staleness` | Compare an approved set with the current set |
| `yoraito_core.close_package` | Close package sections and archive validation |
| `yoraito_core.recon_analysis` | Match analysis and exception aging |
| `yoraito_core.calendar` | Close calendars and country holidays |
| `yoraito_core.crypto` | Envelope encryption with a key provider |
| `yoraito_core.idempotency` | A shared idempotency key store |
| `yoraito_core.ratelimit.SqliteTokenBucket` | A token bucket shared across processes |
| `yoraito_core.mcp.server.register_registry` | Expose a tool registry on an MCP server |
| `yoraito_core.llm` | OpenAI-compatible and Anthropic client, retries, tools, JSON, usage and cost |
| `yoraito_core.llm_litellm` | Optional LiteLLM adapter for provider breadth (extra `llm`) |
| `yoraito_core.aiboundary` | Allowlists, token and spend ceilings, redaction |
| `yoraito_core.prompts` | Versioned templates and a redacted prompt log |
| `yoraito_core.agent` | Tool-calling loop with events, skills, budgets and stop conditions |
| `yoraito_core.runlog` | Redacted JSONL run log with rotation |
| `yoraito_core.eval` | Record, replay and grade calls |
| `yoraito_core.currency` | ISO codes, scaled integers, balance aggregation |
| `yoraito_core.fx` | Dated rates, inverse rates, translation |
| `yoraito_core.mapping` | Layered mapping and deterministic suggestions |
| `yoraito_core.sqlguard` | Read-only and period-bound SQL checks |
| `yoraito_core.files` (extra) | CSV, XLSX and PDF reading |
| `yoraito_core.excel` (extra) | Workbook writing |

### Evidence

```python
from yoraito_core.evidence import EvidencePack

pack = EvidencePack(tool="yoraito-recon", version="0.2.0", meta={"engagement": engagement_id})
pack.add_file("bank.csv")
pack.add_file("gl.csv")
for group in match_groups:
    pack.record("match", group["id"], {"rule": group["rule"], "items": group["items"]})
pack.record("review", "approved", {"by": reviewer, "at": signed_at})
pack.write("recon-evidence.zip", key=signing_key)
```

Verify it anywhere, including on a machine with no Yoraito code:

```bash
python verify.py recon-evidence.zip
YORAITO_EVIDENCE_KEY=<hex> python verify.py recon-evidence.zip
```

### Sign-off

```python
from yoraito_core.signoff import SignoffLedger

with SignoffLedger(path, key=signing_key) as book:
    book.submit("close", state, actor="ana", role="analyst")
    book.decide("close", state, "approved", actor="raj", role="reviewer")
    book.status("close", state)          # signed_off, pending, rejected or reopened
```

`state` is any JSON-serialisable object. The fingerprint covers it, so a change upstream turns a
signed stage into `reopened` instead of leaving a stale approval. The preparer cannot approve.

### Matching

```python
from yoraito_core.matching import Matcher, Record, Rule

result = Matcher(Rule(date_window_days=3)).match(bank_records, ledger_records)
result.matches          # left ids, right ids, kind, score, reason
result.unmatched_left   # hand these to the exception workflow
```

### Period

```python
from yoraito_core.period import FiscalCalendar

cal = FiscalCalendar(start_month=4)
cal.bounds("2026-10"), cal.bounds("2026")
cal.resolve_due_date(cal.bounds("2026-10")[1], 5)
```

### Redaction and trace

```python
from yoraito_core.redact import redact_payload, redact_text
from yoraito_core.trace import bind_trace_id, outbound_headers

safe = redact_payload({"email": email, "api_key": key})
trace_id = bind_trace_id(incoming_id)
headers = outbound_headers()
```

### Network guard

```python
from yoraito_core.netguard import guard_url

guard_url(user_supplied_url, resolve=True)
```

### Skills and tools

```python
from yoraito_core.skills import SkillIndex
from yoraito_core.tools import ToolRegistry

index = SkillIndex.from_source("skills.json")
decision = index.select("match my bank statement", inputs={"bank statement": "chase.csv"})
decision.require(), decision.reasons, decision.ambiguous

registry = ToolRegistry()

@registry.tool(name="pull", description="Pull a company")
def pull(company: str = "demo") -> dict:
    return {"company": company}

registry.invoke("pull", {"company": "demo"})
```

Use the registry for the MCP server and for direct calls, so there is one schema and one audit path.

### The AI runtime

```python
from yoraito_core.agent import Agent
from yoraito_core.llm import LLM
from yoraito_core.aiboundary import Boundary, Policy

llm = LLM.from_env(boundary=Boundary(Policy(max_cost_usd=0.50)))
agent = Agent(llm.as_chat(), registry, skills=index, max_steps=8)
result = agent.run("Match the bank statement and list exceptions")
result.answer, result.events, result.stopped
```

### Audit

```python
from yoraito_core.audit import audit

result = audit(rows, [
    {"type": "completeness", "field": "amount", "action_on_fail": "reject"},
    {"type": "date_valid", "field": "date", "action_on_fail": "reject"},
    {"type": "duplicates", "field": "reference"},
    {"type": "sum", "field": "amount", "parameters": {"expected": 125000}, "action_on_fail": "reject"},
])
result.passed, result.violations, result.warnings
```

### Policy

```python
from yoraito_core.policy import parse_skill_markdown, to_auditor_rules

policy = parse_skill_markdown(skill_md)
rules = to_auditor_rules(policy)
```

## Repo by repo

### yoraito-recon (Neeraj)

- Delete `src/yoraito_recon/evidence.py`. Replace it with `yoraito_core.evidence`; keep the data it
  reads (`get_sources`, `get_match_groups`, `get_exceptions`) and the product-specific record types.
- Replace `src/yoraito_recon/matching.py` with `yoraito_core.matching` and keep only the Tally and
  bank-layout parsing in the repo. If the pandas strategies are needed, use the `matching[pandas]`
  extra once it exists.
- Keep `storage.py`'s tables and queries. Move only the connection, path and JSON-column handling
  to `yoraito_core.storage` and `yoraito_core.paths`.
- Replace `mcp_server.py` with `yoraito_core.mcp.create_server`; keep the `recon_*` tool definitions.

### yoraito-dd (Mayank / mac146)

- Replace `src/yoraito_dd/signoff.py` with `yoraito_core.signoff`. Keep the stage list, labels and
  role ranks in the product; pass the stage state and the preparer into `decide`.
- `audit.py`, `cell_lineage.py`, `deliverable_lineage.py` and `bank_evidence.py` should emit
  `pack.record(...)` entries rather than inventing their own hash format.
- Replace `integrations/oauth.py` and `oauth_tokens.py` with `yoraito_core.oauth` and
  `yoraito_core.secretstore`.
- Replace `mcp_server.py` with `yoraito_core.mcp`.
- Keep the sector packs. They are product content.

### yoraito-model-diff (Neeraj)

- Replace the HMAC review in `src/yoraito_model_diff/review.py` with `yoraito_core.signoff`. Keep
  the review UI, the change classification and the workbook parsing.
- Export evidence through `yoraito_core.evidence` when a review is signed.
- Use `yoraito_core.paths` and `yoraito_core.mcp`.

### yoraito-tax (Vikash)

- Keep the tax forms and calculations.
- Move `storage.py` to `yoraito_core.storage` plus a product schema.
- Replace `mcp_server.py` with `yoraito_core.mcp`.

### yoraito-captable (Vyom)

- Keep the cap table maths.
- Move `storage.py` and `mcp_server.py` the same way as tax.

### yoraito-expenses (Mayank / mac146)

- Keep OCR and the approval UI.
- Move path handling to `yoraito_core.paths`; use `yoraito_core.storage` for the tables.
- PDF and OCR helpers stay in the product until they are shared by a second tool.

### yoraito-sync (Vyom)

- Already on core. Remove any local copies of path, rate-limit or secret handling.
- If a sync produces a deliverable, write it through `yoraito_core.evidence`.

### yoraito-mcp (Vyom)

- Continue to use `yoraito_core.mcp` packs. No duplicate server scaffold.
- Replace the local tool registry in `common/mcp_server/tools/registry.py` with `yoraito_core.tools`,
  and keep only pack-specific tool definitions.
- Adopt `yoraito_core.skills` for the skill manifest so the packs and the website share one format.

## What not to move

- Tax forms, cap table maths, QoE adjustments, DD sector packs, Tally layouts and bank layouts.
- UIs: `webui`, `frontend`, Excel add-ins, desktop shells. Those live in the template repos.
- Heavy dependencies in the base install.
- The paid platform. It is TypeScript on Postgres; port the rules, not the files.

## Endgame assets worth porting next

These are already in `YoraitoAI/endgame` and should follow the same rule: port the logic, not the
framework.

| Source | Where it goes | Why |
|---|---|---|
| `agents/src/workflow/reconciliation/matching/advanced_matching_engine.py` | `yoraito_core.matching` (dataframe extra) | Six strategies: exact, amount/date, fuzzy, split, date variance, composite. Mature and tested. |
| `agents/src/workflow/auditor/deterministic_auditor.py` | `yoraito_core.audit` | **Ported.** Range, pattern, duplicate, completeness, date, sum and sum-match checks. |
| `agents/src/workflow/policy/policy_parser.py` | `yoraito_core.policy` | **Ported.** Parses a skill into rules, actions, validation and output schema. |
| `backend/src/services/closeAuditPackagePure.ts`, `closeAuditPackageZipService.ts` | `yoraito_core.evidence` | The close audit package layout, ZIP structure and contents. |
| `backend/src/services/auditChainService.ts`, `evidenceArchiveService.ts` | `yoraito_core.evidence` | Chain verification and archive rules. |
| `backend/src/services/approvalSeparation.ts`, `approvalsQueuePure.ts` | `yoraito_core.signoff` | Self-approval and override rules. |
| `backend/src/services/accountMappingResolverPure.ts`, `accountMappingSuggest.ts` | `yoraito_core.consolidation` | Deterministic account mapping and suggestions. |
| `agents/src/workflow/reconciliation/analysis/reconciliation_analyzer.py` | `yoraito_core.matching` (analysis helper) | Exception and match analytics. |
| `agents/src/workflow/reconciliation/processors/account_classifier.py` | product or `yoraito_core.matching` | Coding rules, if a second tool needs them. |

## PR checklist

- [ ] Core is pinned to a commit.
- [ ] The product keeps its schema and domain rules.
- [ ] The duplicate module is deleted, not left unused.
- [ ] New tests live next to the new code.
- [ ] `ruff check src tests` and the test suite pass.
- [ ] No new base dependency; extras only.
- [ ] `SECURITY.md` and `TRADEMARK.md` unchanged unless the change adds a surface.
- [ ] Changelog notes the move and any behaviour change.

## Order

0. Core: period, redaction, trace and netguard are shipped. Use them before writing another copy.
1. Neeraj: evidence and matching in recon.
2. Mayank: sign-off and evidence in DD.
3. Neeraj: sign-off in model-diff.
4. Vyom: storage, MCP and OAuth sweep in tax, captable and recon.
5. Mayank: paths and storage in expenses.
6. Vikash: storage and MCP in tax.
7. Core: a `files` extra (xlsx and CSV readers) and a `lineage` helper, then adopt them.

One module per PR. Do not combine the sweep with a feature.

## Endgame and TypeScript

Endgame is the paid platform and is not a Python consumer. Do not add `yoraito-core` to the
TypeScript app.

- Python agents in `endgame/agents`: import `matching`, `matching_fields`, `audit`, `period`,
  `calendar`, `redact`, `runlog`, `evidence`, `signoff`, `staleness`, `skills`, `tools`, `prompts`
  and `llm_litellm`.
- TypeScript services: adopt the contracts. The evidence manifest, sign-off record, tool schema and
  skill manifest are JSON; period keys, SSRF rules and the match verdict are rules.
- Replace the duplicated services with calls to the Python side where they are server-side, or align
  the JSON shape where the service stays in TypeScript.
- Keep tenancy, RBAC, job queues, the AI gateway and storage governance in endgame.

`yoraito` (the paid TypeScript app) follows the same contract rule. `yoraito-site` uses
`@yoraito/ui`. `DSWDBenchmark`, `cpa-billing-mvp`, `netsuite-relay` and the legacy repos have their
own section in their README.

Every repository now carries a "Yoraito Core" section in its README or PRD.
