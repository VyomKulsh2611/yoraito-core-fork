"""Sage Accounting API v3.1 client.

Facts from Sage's developer guides (developer.sage.com/accounting, checked 11
Nov 2026 through Wayback Machine copies, because the live site answers
automated clients with a Cloudflare challenge):

* One base URL for every country: ``https://api.accounting.sage.com/v3.1``
  (guides/regional-considerations, guides/concepts/settings). API v3.1 covers
  Canada, Spain, France, the UK, Ireland and the US; each endpoint's reference
  lists the countries and tiers (Start, Standard, Plus) it is available in.
  The regional guide also names Germany, but no endpoint lists it.
* Businesses (guides/concepts/multi_business, Oct 2025): ``GET /businesses``
  lists every business the user can reach (``id``, ``displayed_as``); a
  request names one in the ``X-Business`` header, and without it Sage uses
  the user's "lead" business, which can change. Every response except
  ``/businesses`` and ``/user`` carries an ``X-Business`` header naming the
  business it was served for. Since July 2025 ``/businesses`` takes
  ``active_only``, ``name``, ``product_family``, ``page`` and ``items_per_page``.
* Pagination (guides/efficiencies/pagination): ``page`` and
  ``items_per_page`` (at most 200, default 20). Responses carry ``$total``,
  ``$page``, ``$next`` (null on the last page), ``$back``, ``$itemsPerPage``
  (``$items_per_page`` on ``/businesses``) and ``$items``. A ``page`` past the
  end returns the last page again, so paging stops on a null ``$next``.
* Limits (guides/concepts/overview, best_practices): 1,296,000 requests a day
  and 150 concurrent requests per app; the limit is "set against the user and
  the app", so one user's businesses share it. Over the limit Sage answers
  429; the guides say to wait and repeat and warn the wait can be up to 24
  hours. No ``Retry-After`` header is documented (it is honoured if present).
* Errors (guides/concepts/response_codes, best_practices) are a JSON list of
  ``{"$severity", "$dataCode", "$message", "$source"}``. 401 with
  ``AccessTokenExpiredError`` means refresh; other 401s mean connect again.
  403 (``MultiUserAccessDenied``) means the user's role lacks that area.
  500 and 503 are worth retrying.

The client keeps well under the daily limit per login, refreshes the access
token once on a 401, backs off on 429 and 5xx, and checks that every response
was served for the business it asked for.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator

import httpx

from ...ratelimit import RateLimiter
from ..writes import JournalEntry, WriteResult, journal_payload
from .auth import SageAuth, SageAuthError

API = "https://api.accounting.sage.com/v3.1"
PAGE_SIZE = 200
# Paths whose responses carry no X-Business header (multi_business guide).
NO_BUSINESS_HEADER = ("businesses", "user")


class SageError(Exception):
    def __init__(self, status: int, message: str, code: str = "") -> None:
        super().__init__(f"Sage API {status}: {message}" + (f" ({code})" if code else ""))
        self.status = status
        self.code = code


class SageNotPermitted(SageError):
    """403: the user's role in Sage does not cover this area (e.g. Journals, Purchases)."""


class SageRateLimited(SageError):
    """Still 429 after backing off; Sage may block the app for up to a day."""


class SageWrongBusiness(SageError):
    """A response was served for another business than the one asked for."""


def _message(response: httpx.Response) -> tuple[str, str]:
    try:
        body = response.json()
    except ValueError:
        return response.reason_phrase or response.text[:200], ""
    first = body[0] if isinstance(body, list) and body else body
    if isinstance(first, dict):
        return (str(first.get("$message") or first.get("message") or response.reason_phrase)[:200],
                str(first.get("$dataCode") or ""))
    return response.reason_phrase, ""


class SageClient:
    def __init__(self, business_id: str, auth_id: str, auth: SageAuth, http: httpx.Client,
                 limiter: RateLimiter | None = None, sleep: Callable[[float], None] = time.sleep,
                 max_attempts: int = 5) -> None:
        if not business_id:
            raise ValueError("a Sage business id is required; see businesses() and choose_business()")
        self.business_id = business_id
        self.auth_id = auth_id
        self.auth = auth
        self.http = http
        # 1,296,000 a day per app is 900 a minute on average; one user's businesses share it.
        self.limiter = limiter or RateLimiter(per_minute=600, per_second=10)
        self.sleep = sleep
        self.max_attempts = max_attempts

    def get(self, path: str, params: dict | None = None):
        return _get(self.http, self.auth, self.auth_id, self.limiter, self.sleep, self.max_attempts, path, params,
                    business_id=self.business_id)

    def _send(self, method: str, path: str, body: dict | None = None) -> dict:
        refreshed = False
        headers = {"Accept": "application/json", "Content-Type": "application/json", "X-Business": self.business_id}
        for attempt in range(1, self.max_attempts + 1):
            self.limiter.acquire(self.auth_id)
            response = self.http.request(method, f"{API}/{path}", json=body, headers={**headers,
                                         "Authorization": f"Bearer {self.auth.access_token(self.auth_id)}"},
                                         timeout=120.0)
            if response.status_code == 401 and not refreshed:
                self.auth.invalidate_access(self.auth_id)
                refreshed = True
                continue
            if response.status_code == 429:
                if attempt < self.max_attempts:
                    retry_after = response.headers.get("Retry-After", "")
                    self.sleep(float(retry_after) if retry_after.isdigit() else min(5.0 * 2 ** (attempt - 1), 120.0))
                    continue
            if response.status_code >= 500 and attempt < self.max_attempts:
                self.sleep(min(2.0 ** attempt, 30.0))
                continue
            if response.status_code in (401, 403):
                message, code = _message(response)
                raise SageNotPermitted(response.status_code, message, code)
            if response.status_code not in (200, 201, 204):
                message, code = _message(response)
                raise SageError(response.status_code, message, code)
            return response.json() if response.content else {}
        raise SageError(0, "gave up after retries")

    def post(self, path: str, body: dict) -> dict:
        return self._send("POST", path, body)

    def put(self, path: str, body: dict) -> dict:
        return self._send("PUT", path, body)

    def delete(self, path: str) -> dict:
        return self._send("DELETE", path)

    def create_journal_entry(self, entry: JournalEntry, dry_run: bool = False) -> WriteResult:
        body = journal_payload("sage", entry)
        if dry_run:
            return WriteResult("sage", "journal_entry", True, raw=body, dry_run=True)
        raw = self.post("journal_entries", body)
        identifier = raw.get("id") if isinstance(raw, dict) else None
        return WriteResult("sage", "journal_entry", True, str(identifier) if identifier else None, raw=raw)

    def paged(self, path: str, params: dict | None = None) -> Iterator[dict]:
        """Every item of an index endpoint, 200 a page, until ``$next`` is null."""
        yield from _paged(self.get, path, params)

    def all(self, path: str, params: dict | None = None) -> list[dict]:
        return list(self.paged(path, params))


def _get(http: httpx.Client, auth: SageAuth, auth_id: str, limiter: RateLimiter, sleep: Callable[[float], None],
         max_attempts: int, path: str, params: dict | None, business_id: str | None = None):
    refreshed = False
    headers = {"Accept": "application/json"}
    if business_id:
        headers["X-Business"] = business_id
    for attempt in range(1, max_attempts + 1):
        limiter.acquire(auth_id)
        response = http.get(f"{API}/{path}", params=params,
                            headers={**headers, "Authorization": f"Bearer {auth.access_token(auth_id)}"},
                            timeout=120.0)
        if response.status_code == 401 and not refreshed:
            auth.invalidate_access(auth_id)
            refreshed = True
            continue
        if response.status_code == 429:
            if attempt < max_attempts:
                retry_after = response.headers.get("Retry-After", "")
                sleep(float(retry_after) if retry_after.isdigit() else min(5.0 * 2 ** (attempt - 1), 120.0))
                continue
            message, code = _message(response)
            raise SageRateLimited(429, message or "rate limit exceeded", code)
        if response.status_code >= 500 and attempt < max_attempts:
            sleep(min(2.0 ** attempt, 30.0))
            continue
        if response.status_code == 401:
            message, code = _message(response)
            raise SageAuthError(f"Sage refused the login ({code or message}); connect again", code)
        if response.status_code == 403:
            message, code = _message(response)
            raise SageNotPermitted(403, message, code)
        if response.status_code != 200:
            message, code = _message(response)
            raise SageError(response.status_code, message, code)
        served = response.headers.get("X-Business")
        if business_id and served and served != business_id and path.split("/")[0] not in NO_BUSINESS_HEADER:
            raise SageWrongBusiness(200, f"asked for business {business_id}, Sage answered for {served}")
        return response.json()
    raise SageError(0, "gave up after retries")


def _paged(get: Callable, path: str, params: dict | None) -> Iterator[dict]:
    page, seen = 1, 0
    while True:
        body = get(path, {**(params or {}), "page": page, "items_per_page": PAGE_SIZE})
        if isinstance(body, list):  # an endpoint that does not page
            yield from body
            return
        items = body.get("$items") or []
        yield from items
        seen += len(items)
        total = body.get("$total")
        if not body.get("$next") or not items or (isinstance(total, int) and seen >= total):
            return
        page += 1


def businesses(auth: SageAuth, auth_id: str, http: httpx.Client, active_only: bool = True,
               limiter: RateLimiter | None = None, sleep: Callable[[float], None] = time.sleep) -> list[dict]:
    """The businesses this login can read (``id`` and ``displayed_as``), sent without ``X-Business``."""
    limiter = limiter or RateLimiter(per_minute=600, per_second=10)
    params = {"active_only": "true"} if active_only else {}

    def get(path: str, query: dict):
        return _get(http, auth, auth_id, limiter, sleep, 5, path, query)

    return list(_paged(get, "businesses", params))


def choose_business(found: list[dict], business_id: str | None = None) -> dict:
    """The business to sync: the one named, or the only one the login can see.

    Never falls back to Sage's lead business: it can change under a running
    sync (multi_business guide), and data would land in the wrong tenant.
    """
    if business_id:
        for business in found:
            if business.get("id") == business_id:
                return business
        raise ValueError(f"this Sage login cannot see business {business_id}")
    if len(found) == 1:
        return found[0]
    if not found:
        raise ValueError("this Sage login can see no active business")
    names = ", ".join(f"{b.get('displayed_as')} ({b.get('id')})" for b in found)
    raise ValueError(f"this Sage login can see {len(found)} businesses; choose one: {names}")
