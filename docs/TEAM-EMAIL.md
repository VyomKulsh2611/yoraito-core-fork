# Email to the team

**Subject: Yoraito Core 0.2.0 is ready. Pin it, migrate one module at a time, and tell me what is blocked.**

Hi all,

Core 0.2.0 is pushed and built. Commit `8586c6a`, wheel `yoraito_core-0.2.0-py3-none-any.whl`, 174
tests. `@yoraito/ui` 0.2.0 is at `624630c` with 21 tests.

What core now covers:

- storage, ledger, money, secrets, OAuth, six connectors, consolidation, MCP
- evidence packs, close packages, links, hash chain, offline verifier
- sign-off with fingerprints, stage roles, dual control, delegation and override
- matching by amount, by arbitrary fields, verdict checks and exception aging
- audit checks with plugins and silent-zero detection
- periods (monthly, weekly, 4-4-5), close calendars and country holidays
- currency, FX, mapping, SQL guard, file readers, Excel
- LLM client, LiteLLM adapter, AI boundary, prompts, agent, tool registry, run log, evaluation
- crypto envelopes, idempotency, shared rate limiter, guarded HTTP client, trace

Read `docs/GENERICITY.md` before you change an interface. Read `docs/ADOPTION.md` for the mapping.

## Rules

1. Pin core to `8586c6a` until it is on PyPI. After that, pin `>=0.2,<0.3`.
2. Install only the extras you need: `mcp`, `files`, `excel`, `llm`, `sqlguard`, `period`, `exchange`.
3. Keep product schemas and domain rules in the product. Core is primitives.
4. Delete the duplicate you replace. Do not leave both paths.
5. One module per PR. `ruff check src tests` and the test suite must pass. Note the move in the changelog.
6. No new base dependency. If a change needs one, it goes behind an extra.

## Endgame and the other platforms

**endgame** is the paid platform: TypeScript plus Python agents. Do not make the TypeScript app depend
on a Python package.

- Python agents: use `matching` and `matching_fields`, `audit`, `period` and `calendar`, `redact` and
  `runlog`, `evidence` and `signoff` and `staleness`, `skills` and `tools` and `prompts`, `llm_litellm`.
- TypeScript: adopt the JSON contracts, not the code. Evidence manifest, sign-off record, tool schema,
  skill manifest, period keys, SSRF rules, match verdict.
- Converge the services instead of duplicating them: `closeAuditPackage*` and `auditChainService` on
  `core.evidence`; `approvalSeparation` on `core.signoff`; `fiscalCalendar` on `core.period`;
  `ssrfGuard` on `core.netguard`; `advanced_matching_engine` on `core.matching`.
- Keep tenancy, RBAC, jobs, the AI gateway and storage governance in endgame.

**yoraito** is the paid TypeScript app. Same contracts, no Python dependency. Keep Postgres,
multi-tenancy, billing and the gateway there.

**yoraitowork** uses the AI runtime only if it serves finance tasks. Otherwise it stays independent.

**yoraito-site** uses `@yoraito/ui` for shared components and nothing else from core.

**DSWDBenchmark** uses `files`, `excel`, `currency` and `period` where it reports figures.
**cpa-billing-mvp** uses `currency`, `mapping`, `period`, `files` and `excel`.
**netsuite-relay** follows `core.oauth` and the NetSuite connector.
**reedai** and **crecams** are legacy; reuse `redact`, `trace`, `files` and `netguard` if touched.

Every repository now has a "Yoraito Core" section in its README or PRD with the exact list.

## Owners and order

**Neeraj, recon**
- Replace `src/yoraito_recon/evidence.py` with `yoraito_core.evidence` and `close_package`.
- Replace `src/yoraito_recon/matching.py` with `yoraito_core.matching`. Keep the bank and Tally layouts.
- Replace `mcp_server.py` with `yoraito_core.mcp.server.register_registry`.
- Keep the storage tables; move only the connection and path handling.

**Neeraj, model-diff**
- Replace the HMAC review in `src/yoraito_model_diff/review.py` with `yoraito_core.signoff`. Keep the UI.
- Use `yoraito_core.evidence` when a review is signed.
- Use `yoraito_core.paths` and `yoraito_core.mcp`.

**Mayank, DD**
- Replace `src/yoraito_dd/signoff.py` with `yoraito_core.signoff`. Keep the stage list and labels; pass the stage roles.
- Route `audit.py`, `cell_lineage.py`, `deliverable_lineage.py` and `bank_evidence.py` through `core.evidence`.
- Replace `integrations/oauth.py` and `oauth_tokens.py` with `core.oauth` and `core.secretstore`.
- Replace `mcp_server.py` with `core.mcp`.

**Mayank, expenses**
- Move path handling to `core.paths`, storage to `core.storage`.
- Keep OCR in the product.

**Vyom, core, sync, mcp, captable**
- Core: review the new modules and the release workflow.
- Sync and mcp: remove local copies of paths, rate limits and secrets.
- Captable: move `storage.py` and `mcp_server.py` to core.

**Vikash, tax**
- Move `storage.py` to `core.storage` and `mcp_server.py` to `core.mcp`.
- Keep the tax forms and calculations.

Not started: evidence, covenant, lineage, reporting, model, payables, revenue, billing, cre, spend.
Do not start these until the five modules above are migrated.

## Acceptance for each PR

- Core is pinned.
- The duplicate is deleted.
- Tests and `ruff` pass.
- No new base dependency.
- The changelog names the move.
- A short note in the PR says which core module replaced what.

## What I need from you before we can finish

1. **Make `YoraitoAI/yoraito-core` public, or give CI a token.** External repos cannot install a private git dependency. This is the first blocker for every migration.
2. **Configure PyPI trusted publishing** for `YoraitoAI/yoraito-core`, workflow `release.yml`, so a `v*` tag publishes. The build and the workflow are ready.
3. **Add an npm token** for `@yoraito/ui`, and confirm the package name and scope.
4. **Code signing** for Windows and macOS before the Labs launch. Core has no part in it, but the tools do.

Until 1 and 2 are done, the migrations stay on a local branch. Nothing else is blocking the code.

Reply with the repo you are taking, the commit you pinned, and the date you expect the first PR.

Thanks,
Vikash
