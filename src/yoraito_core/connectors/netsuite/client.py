"""NetSuite SuiteQL client over REST web services.

Facts from Oracle's NetSuite Help Center (docs.oracle.com/en/cloud/saas/netsuite/ns-online-help,
checked 11 Nov 2026):

* SuiteQL over REST (section_157909186990.html): ``POST
  https://<accountID>.suitetalk.api.netsuite.com/services/rest/query/v1/suiteql?limit=..&offset=..``
  with the query in ``{"q": ...}`` and the required header ``Prefer: transient``.
  The response has ``links``, ``count``, ``hasMore``, ``offset``,
  ``totalResults`` and ``items``; each item carries its own ``links``. One
  query returns at most 100,000 results (more needs SuiteAnalytics Connect).
* Paging (section_156414087576.html): 1,000 results a page by default and at
  most 1,000 pages; ``offset`` must be divisible by ``limit``.
* SuiteQL limitations (section_156257796125.html): the casing of field names in
  results can change between releases, so keys are lower-cased here; Oracle SQL
  syntax is recommended over SQL-92 for performance.
* Errors (section_156570709583.html): bodies carry ``status`` and
  ``o:errorDetails`` (``detail``, ``o:errorCode``). 401 ``INVALID_LOGIN``; 429
  ``CONCURRENCY_LIMIT_EXCEEDED`` ("retry sending the request"); 500
  ``UNEXPECTED_ERROR`` with an error id for Oracle support.
* Governance (subsect_1559222360.html, bridgehead_1500275603.html): REST web
  services count toward one account-wide concurrency limit shared with SOAP
  and RESTlets: 5 on Standard tier and on developer accounts, 15 Premium, 20
  Enterprise and Ultimate, plus 10 per SuiteCloud Plus license. A request
  running over 15 minutes times out. Oracle documents no per-minute or daily
  request limit for REST web services.

What the docs leave unclear: whether a 429 carries ``Retry-After`` (the client
uses it when present and backs off exponentially otherwise), and how values
are typed in ``items`` (the sample shows a COUNT as a string), so amounts are
parsed from either text or JSON numbers.

The pool is shared with the customer's other integrations and a Standard
account has only 5 slots, so the client keeps at most two requests in flight
per account (across every subsidiary connector in this process) and paces
calls with a :class:`RateLimiter`. It refreshes the access token once on a
401 and backs off on a 429 or a 5xx.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator

import httpx

from ...ratelimit import RateLimiter
from ..writes import JournalEntry, WriteResult, journal_payload
from .auth import NetSuiteAuth, api_base, normalize_account_id

SUITEQL_PATH = "/services/rest/query/v1/suiteql"
PAGE_SIZE = 1000
MAX_RESULTS = 100_000
DEFAULT_CONCURRENCY = 2
REQUEST_TIMEOUT = 900.0  # NetSuite stops a request after 15 minutes

# Shared by every client in the process, keyed by account: subsidiaries of one
# account draw on the same NetSuite concurrency pool.
_DEFAULT_LIMITER = RateLimiter(per_minute=300, per_second=5)
_GATES: dict[str, threading.BoundedSemaphore] = {}
_GATES_LOCK = threading.Lock()


def concurrency_gate(account_id: str, limit: int = DEFAULT_CONCURRENCY) -> threading.BoundedSemaphore:
    """The in-process gate for an account (created with ``limit`` on first use)."""
    with _GATES_LOCK:
        return _GATES.setdefault(account_id, threading.BoundedSemaphore(limit))


class NetSuiteError(Exception):
    def __init__(self, status: int, message: str, code: str = "") -> None:
        super().__init__(f"NetSuite {status}: {message}" + (f" ({code})" if code else ""))
        self.status = status
        self.code = code


class SuiteQLTooManyResults(NetSuiteError):
    """A query matches more rows than SuiteQL over REST returns (100,000); narrow it."""


def _error(response: httpx.Response) -> tuple[str, str]:
    try:
        body = response.json()
    except ValueError:
        return response.text[:200] or response.reason_phrase, ""
    if not isinstance(body, dict):
        return response.reason_phrase, ""
    details = body.get("o:errorDetails") or []
    first = details[0] if details and isinstance(details[0], dict) else {}
    message = first.get("detail") or body.get("title") or body.get("error") or response.reason_phrase
    code = first.get("o:errorCode") or body.get("o:errorCode") or ""
    return str(message)[:300], str(code)


def _item(raw: dict) -> dict:
    return {str(k).lower(): v for k, v in raw.items() if str(k).lower() != "links"}


class NetSuiteClient:
    def __init__(self, account_id: str, auth: NetSuiteAuth, http: httpx.Client,
                 limiter: RateLimiter | None = None, gate: threading.Semaphore | None = None,
                 sleep: Callable[[float], None] = time.sleep, max_attempts: int = 5,
                 page_size: int = PAGE_SIZE, max_results: int = MAX_RESULTS) -> None:
        self.account_id = normalize_account_id(account_id)
        self.auth = auth
        self.http = http
        self.url = api_base(self.account_id) + SUITEQL_PATH
        self.limiter = limiter or _DEFAULT_LIMITER
        self.gate = gate or concurrency_gate(self.account_id)
        self.sleep = sleep
        self.max_attempts = max_attempts
        if not 1 <= page_size <= PAGE_SIZE:
            raise ValueError("page_size must be 1-1000")
        self.page_size = page_size
        self.max_results = max_results

    def page(self, sql: str, limit: int, offset: int = 0) -> dict:
        """One page of a SuiteQL query: the raw response body."""
        if offset % limit:
            raise ValueError("NetSuite needs offset divisible by limit")
        refreshed = False
        for attempt in range(1, self.max_attempts + 1):
            self.limiter.acquire(self.account_id)
            with self.gate:
                response = self.http.post(
                    self.url, params={"limit": limit, "offset": offset}, json={"q": sql}, timeout=REQUEST_TIMEOUT,
                    headers={"Authorization": f"Bearer {self.auth.access_token(self.account_id)}",
                             "Prefer": "transient", "Content-Type": "application/json",
                             "Accept": "application/json"},
                )
            if response.status_code == 401 and not refreshed:
                self.auth.invalidate_access(self.account_id)
                refreshed = True
                continue
            if response.status_code == 429 and attempt < self.max_attempts:
                retry_after = response.headers.get("Retry-After", "")
                self.sleep(float(retry_after) if retry_after.isdigit() else min(2 ** attempt, 60))
                continue
            if response.status_code >= 500 and attempt < self.max_attempts:
                self.sleep(min(2 ** attempt, 60))
                continue
            if response.status_code != 200:
                message, code = _error(response)
                raise NetSuiteError(response.status_code, message, code)
            body = response.json()
            if not isinstance(body, dict):
                raise NetSuiteError(200, "unexpected SuiteQL response")
            return body
        raise NetSuiteError(0, "gave up after retries")

    def _record(self, method: str, record_type: str, body: dict | None = None,
                record_id: str | None = None) -> dict:
        url = f"{api_base(self.account_id)}/services/rest/record/v1/{record_type}"
        if record_id:
            url += "/" + str(record_id)
        refreshed = False
        for attempt in range(1, self.max_attempts + 1):
            self.limiter.acquire(self.account_id)
            with self.gate:
                response = self.http.request(
                    method, url, json=body, timeout=REQUEST_TIMEOUT,
                    headers={"Authorization": f"Bearer {self.auth.access_token(self.account_id)}",
                             "Content-Type": "application/json", "Accept": "application/json"},
                )
            if response.status_code == 401 and not refreshed:
                self.auth.invalidate_access(self.account_id)
                refreshed = True
                continue
            if response.status_code == 429 and attempt < self.max_attempts:
                retry_after = response.headers.get("Retry-After", "")
                self.sleep(float(retry_after) if retry_after.isdigit() else min(2 ** attempt, 60))
                continue
            if response.status_code >= 500 and attempt < self.max_attempts:
                self.sleep(min(2 ** attempt, 60))
                continue
            if response.status_code not in (200, 201, 204):
                message, code = _error(response)
                raise NetSuiteError(response.status_code, message, code)
            return response.json() if response.content else {}
        raise NetSuiteError(0, "gave up after retries")

    def create_record(self, record_type: str, body: dict) -> dict:
        return self._record("POST", record_type, body)

    def update_record(self, record_type: str, record_id: str, body: dict) -> dict:
        return self._record("PUT", record_type, body, record_id)

    def delete_record(self, record_type: str, record_id: str) -> dict:
        return self._record("DELETE", record_type, None, record_id)

    def create_journal_entry(self, entry: JournalEntry, dry_run: bool = False) -> WriteResult:
        body = journal_payload("netsuite", entry)
        if dry_run:
            return WriteResult("netsuite", "journal_entry", True, raw=body, dry_run=True)
        raw = self.create_record("journalEntry", body)
        identifier = raw.get("id") or raw.get("internalId")
        return WriteResult("netsuite", "journal_entry", True, str(identifier) if identifier else None, raw=raw)

    def query(self, sql: str) -> Iterator[dict]:
        """Every row of a SuiteQL query, page by page, keys lower-cased.

        The query must have an ``ORDER BY`` on a unique key: pages are fetched
        by offset, and without a stable order rows can repeat or go missing.
        """
        offset = 0
        while True:
            body = self.page(sql, self.page_size, offset)
            total = body.get("totalResults")
            if isinstance(total, (int, str)) and str(total).isdigit() and int(total) > self.max_results:
                raise SuiteQLTooManyResults(200, f"query matches {total} rows; SuiteQL returns at most "
                                                 f"{self.max_results}")
            items = body.get("items") or []
            for raw in items:
                yield _item(raw)
            if not items or not body.get("hasMore"):
                return
            offset += self.page_size
            if offset >= self.max_results:
                raise SuiteQLTooManyResults(200, f"query has more than {self.max_results} rows")

    def all(self, sql: str) -> list[dict]:
        return list(self.query(sql))
