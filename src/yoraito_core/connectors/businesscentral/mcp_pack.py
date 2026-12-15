"""Business Central as MCP tools: the ``businesscentral`` pack for yoraito-mcp, and a server of its own
(``yoraito-businesscentral-mcp``). YoraitoWork starts the server for its Business Central connector.

Settings come from the environment, and each tool may name another company (its id or name, see ``bc_companies``):

* ``YORAITO_BC_TENANT``: the Entra tenant (id or domain); ``YORAITO_BC_ENVIRONMENT`` (default ``production``);
* ``YORAITO_BC_CLIENT_ID`` and ``YORAITO_BC_CLIENT_SECRET``: the Entra app registered in Business Central with
  read-only permission sets;
* ``YORAITO_BC_COMPANY``: the default company;
* ``YORAITO_BC_FAKE_LEDGER``: instead of a login, a ledger export (CSV or .xlsx) served by
  :class:`~.fake.FakeBusinessCentral`, for a demo before the client grants access. Its results say ``"fake": true``.

Read-only. Needs ``yoraito-core[mcp]`` (and the ``files`` extra for an .xlsx fake ledger).
"""

from __future__ import annotations

import os
from collections.abc import Callable
from datetime import date
from functools import lru_cache
from typing import Any

import httpx

from ...mcp import ToolAudit, audited
from ...secretstore import MemorySecretStore
from ..sage.reports import trial_balance_rows
from .auth import BusinessCentralApp, BusinessCentralAuth, save_app
from .client import BusinessCentralClient, companies
from .connector import BusinessCentralConnector, _relabel
from .fake import FakeBusinessCentral, rows_from_export

PRODUCT = "Microsoft Dynamics 365 Business Central, read through yoraito-core's Business Central connector."
WORKFLOW = """\
- bc_companies lists the companies in the environment; pass one (id or name) as `company`, or set YORAITO_BC_COMPANY.
- bc_accounts reads the chart of accounts with each account's category.
- bc_general_ledger reads posted ledger entries for a date range, optionally for one account number.
- bc_trial_balance computes the trial balance at a date from the ledger (debits equal credits).
- Every tool only reads. Postings stay in Business Central.
"""


class _Session:
    def __init__(self) -> None:
        fake_path = os.environ.get("YORAITO_BC_FAKE_LEDGER", "").strip()
        self.fake = bool(fake_path)
        if self.fake:
            server = FakeBusinessCentral()
            rows, names = rows_from_export(fake_path)
            server.add_company_from_rows(os.environ.get("YORAITO_BC_COMPANY") or "Demo company", rows,
                                         account_names=names, currency=os.environ.get("YORAITO_BC_CURRENCY") or "USD")
            self.tenant, self.environment = server.tenant, server.environment
            client_id, secret = server.client_id, server.client_secret
            self.http = httpx.Client(transport=server.transport())
        else:
            self.tenant = os.environ.get("YORAITO_BC_TENANT", "").strip()
            self.environment = os.environ.get("YORAITO_BC_ENVIRONMENT", "").strip() or "production"
            client_id = os.environ.get("YORAITO_BC_CLIENT_ID", "").strip()
            secret = os.environ.get("YORAITO_BC_CLIENT_SECRET", "").strip()
            if not (self.tenant and client_id and secret):
                raise ValueError("Set YORAITO_BC_TENANT, YORAITO_BC_CLIENT_ID and YORAITO_BC_CLIENT_SECRET "
                                 "(or YORAITO_BC_FAKE_LEDGER for a demo).")
            self.http = httpx.Client()
        secrets = MemorySecretStore()
        save_app(secrets, BusinessCentralApp(self.tenant, client_id, secret))
        self.auth = BusinessCentralAuth(secrets, self.http)

    def companies(self) -> list[dict]:
        return companies(self.tenant, self.environment, self.auth, self.http)

    def connector(self, company: str | None) -> BusinessCentralConnector:
        wanted = (company or os.environ.get("YORAITO_BC_COMPANY") or "").strip()
        listed = self.companies()
        match = [c for c in listed if wanted and wanted in (c.get("id"), c.get("name"), c.get("displayName"))]
        if not match and len(listed) == 1:
            match = listed
        if not match:
            names = ", ".join(str(c.get("name")) for c in listed) or "none"
            raise ValueError(f"Name the company (one of: {names}), or set YORAITO_BC_COMPANY.")
        return BusinessCentralConnector(BusinessCentralClient(self.tenant, self.environment, match[0]["id"], self.auth,
                                                              self.http))


@lru_cache(maxsize=1)
def _session() -> _Session:
    return _Session()


def _day(value: str, label: str) -> date:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        raise ValueError(f"{label}: not a date ({value!r}); use YYYY-MM-DD") from None


def add_tools(server, audit: ToolAudit, session: Callable[[], _Session] = _session) -> None:
    from mcp.types import ToolAnnotations

    read = ToolAnnotations(read_only_hint=True, open_world_hint=False)

    @server.tool(name="bc_companies", annotations=read)
    @audited(audit, "bc_companies")
    def bc_companies() -> dict[str, Any]:
        """The companies in the Business Central environment (id, name)."""
        s = session()
        return {"fake": s.fake, "companies": [{"id": c.get("id"), "name": c.get("name") or c.get("displayName")}
                                              for c in s.companies()]}

    @server.tool(name="bc_accounts", annotations=read)
    @audited(audit, "bc_accounts")
    def bc_accounts(company: str | None = None) -> dict[str, Any]:
        """The chart of accounts: number, name, category (Assets, Liabilities, Equity, Income, CostOfGoodsSold,
        Expense), sub-category, account type and whether it is blocked."""
        s = session()
        connector = s.connector(company)
        return {"fake": s.fake, "company": connector.company_settings().name,
                "accounts": [{"number": a.get("number"), "name": a.get("displayName"), "category": a.get("category"),
                              "sub_category": a.get("subCategory"), "account_type": a.get("accountType"),
                              "blocked": a.get("blocked")} for a in connector.accounts().values()]}

    @server.tool(name="bc_general_ledger", annotations=read)
    @audited(audit, "bc_general_ledger")
    def bc_general_ledger(start: str, end: str, account_number: str | None = None, company: str | None = None,
                          limit: int = 5000) -> dict[str, Any]:
        """Posted ledger entries from `start` to `end` (YYYY-MM-DD), optionally for one account number. Debit and
        credit are positive; `limit` caps the rows returned (the total is always given)."""
        s = session()
        connector = s.connector(company)
        rows = connector.ledger_rows(connector._entries(_day(start, "start"), _day(end, "end")))
        if account_number:
            rows = [r for r in rows if str(r["account_code"]) == str(account_number).strip()]
        keep = ("transaction_date", "doc_number", "transaction_type", "account_code", "account_name", "memo", "debit",
                "credit", "line_item_id")
        return {"fake": s.fake, "company": connector.company_settings().name,
                "currency": connector.company_settings().home_currency, "total_rows": len(rows),
                "entries": [{k: r[k] for k in keep} for r in rows[: max(0, int(limit))]]}

    @server.tool(name="bc_trial_balance", annotations=read)
    @audited(audit, "bc_trial_balance")
    def bc_trial_balance(as_of: str, company: str | None = None) -> dict[str, Any]:
        """The trial balance at `as_of` (YYYY-MM-DD), computed from every ledger entry up to that date: income and
        expense from the start of that fiscal year, earlier years' profit on a retained-earnings row."""
        s = session()
        connector = s.connector(company)
        day = _day(as_of, "as_of")
        rows = connector.ledger_rows(connector._entries(None, day))
        postings = [(r["account_id"], r["transaction_date"], r["debit"] - r["credit"]) for r in rows]
        tb = _relabel(trial_balance_rows(postings, connector.account_infos(), connector.tenant_id, day,
                                         connector.year_end(), connector.company_settings().home_currency))
        debit, credit = sum(r["debit"] for r in tb), sum(r["credit"] for r in tb)
        return {"fake": s.fake, "company": connector.company_settings().name, "as_of": day.isoformat(),
                "currency": connector.company_settings().home_currency, "total_debit": debit, "total_credit": credit,
                "accounts": [{"number": r["account_code"], "name": r["account_name"],
                              "classification": r["classification"], "debit": r["debit"], "credit": r["credit"]}
                             for r in tb]}

    @server.tool(name="bc_capabilities", annotations=read)
    @audited(audit, "bc_capabilities")
    def bc_capabilities() -> dict[str, Any]:
        """What this connector can do: it reads; it never posts."""
        return {"read": True, "write": False, "resources": ["companies", "accounts", "generalLedgerEntries"]}


def register(server, context) -> None:
    """yoraito-mcp pack ``businesscentral``."""
    add_tools(server, context.audit)


def build_server(audit: ToolAudit | None = None):
    from ...mcp import create_server
    from ...mcp.boundary import server_instructions
    from ...paths import app_dir

    server = create_server("yoraito-businesscentral", server_instructions(PRODUCT, WORKFLOW))
    add_tools(server, audit or ToolAudit(app_dir("businesscentral") / "tool_calls.jsonl"))
    return server


def main() -> None:
    """``yoraito-businesscentral-mcp``: the bc_* tools over stdio."""
    build_server().run(transport="stdio")


if __name__ == "__main__":
    main()
