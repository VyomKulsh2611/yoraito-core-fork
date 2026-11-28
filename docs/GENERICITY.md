# Genericity: the contract, the strategy, and how to extend

Core is a set of primitives, not a close product. A primitive should have a stable contract and a
replaceable strategy. The contract is what consumers depend on; the strategy is what differs by
business.

## The rule

- **Contract fixed, strategy pluggable.** An evidence pack has a fixed format; a period has a
  cadence strategy; a matcher has field rules.
- **A shape assumption belongs in a convenience, not in the engine.** `Record` and `Matcher` are the
  amount-and-date shortcut. `FieldMatcher` is the general engine.
- **Opinionated where a standard is the value.** The evidence manifest, the sign-off record and the
  tool schema are fixed on purpose. A different format would defeat the point.

## Module by module

| Module | Contract | Strategy or extension point |
|---|---|---|
| `evidence` | Manifest, files, links, hash chain, HMAC | Add bytes or files; links are arbitrary refs |
| `signoff` | Append-only decisions, fingerprints | `role_ranks`, `min_approval_role`, `override_role` |
| `matching` | `Record`, `Rule`, `Result` | Amount-based default; see `matching_fields` for anything else |
| `matching_fields` | `FieldRule`, `FieldMatcher` | Any getter and scorer, separate left and right getters, custom ids |
| `matching_table` | `ColumnMap` | Pass columns explicitly, or use `matching_fields` |
| `matching_verdict` | Verdict column and two sides | Only for reconciliation outputs; do not generalise it |
| `period` | `FiscalCalendar` | `MonthlyScheme`, `WeeklyScheme`, `FourFourFiveScheme`, or your own `bounds`/`period_key` |
| `files` | `TableOptions`, list of dicts | `register_reader`; header row, sheet, delimiter, encoding |
| `audit` | `Finding`, `AuditResult` | `register_check(kind, function)` |
| `skill_policy` | Skill markdown sections | Section names and syntax are our format; `policy` is an alias |
| `skills` | Manifest fields | Scoring is keyword and input-fit; an embedding scorer can be added beside it |
| `tools` | JSON-schema subset, keyword arguments | Any handler; synchronous today |
| `llm` | `ChatMessage`, `ChatResult` | HTTP providers; `llm_litellm` for breadth |
| `agent` | One request, a tool loop, events | Sync and sequential today; LangGraph can adapt it later |
| `currency` | ISO 4217, scaled int | `scale` is a parameter; aggregation keys are parameters |
| `fx` | Dated `Rate` | `RateProvider` |
| `mapping` | Source code to standard code | Layer precedence; suggestions are deterministic |
| `sqlguard` | One statement, read only | Regex or the `sqlglot` parser, with a dialect |
| `connectors` | Read plus `create_journal_entry`, `create_expense`, raw `post`/`put`/`delete` | Provider clients; the capability matrix states what is supported |
| `excel` | Rows of dicts | Header, freeze, filter, widths; product layouts stay in the product |
| `redact` | `RedactionPolicy` | Patterns, PII toggles, placeholder |
| `trace`, `netguard`, `runlog`, `eval`, `staleness` | No data shape | Behaviour is configured by arguments |
| `calendar` | `CloseTask` | Any `FiscalCalendar` scheme and holiday set |
| `close_package` | Sections, files, records | Required sections are arguments |
| `recon_analysis` | Result objects | Works on both matchers; thresholds are arguments |
| `crypto` | Envelope format | `KeyProvider`: static, environment, KMS later |
| `idempotency` | Key and JSON value | TTL and path are arguments |
| `ratelimit.SqliteTokenBucket` | Key, rate, burst | Shared by processes; clock is injectable |

## Extending, with examples

**A different period cadence**

```python
class MyScheme:
    def bounds(self, period): ...
    def period_key(self, day): ...
    def fiscal_year_key(self, day): ...

cal = FiscalCalendar(scheme=MyScheme())
```

**A different matcher**

```python
from yoraito_core.matching_fields import FieldMatcher, FieldRule, key, numeric_tolerance, date_window

matcher = FieldMatcher([
    FieldRule("gross", key("gross_amount"), numeric_tolerance(abs_tol="0.01"), required=True,
              right_getter=key("amount_gross")),
    FieldRule("posted", key("posting_date"), date_window(5), right_getter=key("date")),
], threshold=0.7, left_id_getter=key("line_id"), right_id_getter=key("id"))
```

**A new file format**

```python
from yoraito_core.files import TableOptions, register_reader
register_reader("parquet", lambda path, options: ... )
```

**A product-specific audit check**

```python
from yoraito_core.audit import Finding, register_check

def no_weekend_postings(rows, rule, params, fields):
    ...  # return Finding objects

register_check("no_weekend_postings", no_weekend_postings)
```

**A different provider**

Use `yoraito_core.llm.LLM` for OpenAI-compatible or Anthropic over HTTP, or
`yoraito_core.llm_litellm.LiteLLMClient` for one name per provider. Both return `ChatResult`, so the
agent and the tools do not change.

## Open source we lean on

- **litellm** for provider breadth, behind an optional adapter.
- **mcp** (official SDK) for tools and servers.
- **sqlglot** for the optional SQL parser and, later, lineage.
- **openpyxl** and **pypdf** for files.
- **LangGraph** as an optional agent-graph adapter, not a dependency.
- **assistant-ui** or **@chatscope/chat-ui-kit-react** for richer chat surfaces in `yoraito-ui`, if
  the thin components are not enough.

## What stays opinionated

The evidence manifest, the sign-off record, the tool schema and the skill manifest. They are
contracts between products and between a product and an auditor. Making them configurable would make
them incomparable.
