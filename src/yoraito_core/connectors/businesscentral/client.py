"""Business Central API v2.0 client.

Facts from Microsoft Learn (dynamics365/business-central/dev-itpro/api-reference/v2.0, checked 14 Dec 2026):

* base URL (endpoints-apis-for-dynamics): ``https://api.businesscentral.dynamics.com/v2.0/<tenant>/<environment>/api/v2.0``;
  the environment name (``production``, ``sandbox``, ...) must be in the URI. Companies are listed at
  ``/companies`` and every other resource sits under ``/companies(<id>)/``;
* OData v4: lists answer ``{"value": [...]}`` and, when there is more, ``@odata.nextLink`` (a full URL to follow
  as is). ``Prefer: odata.maxpagesize=<n>`` asks for bigger pages; ``$filter``, ``$select`` and ``$orderby`` work on
  the resources read here;
* errors answer ``{"error": {"code", "message"}}``; 429 (too many requests) carries ``Retry-After``, and 5xx is
  worth retrying (operational limits page: 6,000 requests per five minutes per user, at most 5 at once).

The client refreshes the token once on a 401, backs off on 429 and 5xx, and keeps a per-tenant pace well under
the documented limit.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator

import httpx

from ...ratelimit import RateLimiter
from .auth import BusinessCentralAuth

API_ROOT = "https://api.businesscentral.dynamics.com/v2.0"
PAGE_SIZE = 5000


def api_base(tenant: str, environment: str) -> str:
    if not tenant or not environment:
        raise ValueError("a Business Central tenant and environment name are required")
    return f"{API_ROOT}/{tenant}/{environment}/api/v2.0"


class BusinessCentralError(Exception):
    def __init__(self, status: int, message: str, code: str = "") -> None:
        super().__init__(f"Business Central API {status}: {message}" + (f" ({code})" if code else ""))
        self.status = status
        self.code = code


class BusinessCentralNotPermitted(BusinessCentralError):
    """403: the Entra app's permission sets in Business Central do not reach this resource."""


class BusinessCentralRateLimited(BusinessCentralError):
    """Still 429 after backing off."""


def _error(response: httpx.Response) -> BusinessCentralError:
    try:
        body = response.json().get("error") or {}
    except (ValueError, AttributeError):
        body = {}
    message = str(body.get("message") or response.reason_phrase or response.text[:200])[:300]
    code = str(body.get("code") or "")
    kind = {403: BusinessCentralNotPermitted, 429: BusinessCentralRateLimited}.get(response.status_code,
                                                                                  BusinessCentralError)
    return kind(response.status_code, message, code)


def _request(http: httpx.Client, auth: BusinessCentralAuth, tenant: str, limiter: RateLimiter,
             sleep: Callable[[float], None], max_attempts: int, url: str, params: dict | None) -> dict:
    refreshed = False
    for attempt in range(1, max_attempts + 1):
        limiter.acquire(tenant)
        response = http.get(url, params=params, headers={
            "Accept": "application/json", "Prefer": f"odata.maxpagesize={PAGE_SIZE}",
            "Authorization": f"Bearer {auth.access_token(tenant)}"}, timeout=120.0)
        if response.status_code == 401 and not refreshed:
            auth.invalidate_access(tenant)
            refreshed = True
            continue
        if response.status_code == 429 or response.status_code >= 500:
            if attempt < max_attempts:
                try:
                    wait = float(response.headers.get("Retry-After") or 0)
                except ValueError:
                    wait = 0.0
                sleep(max(wait, min(2 ** attempt, 60)))
                continue
        if response.status_code >= 400:
            raise _error(response)
        return response.json()
    raise BusinessCentralError(0, f"no answer after {max_attempts} attempts")


class BusinessCentralClient:
    def __init__(self, tenant: str, environment: str, company_id: str, auth: BusinessCentralAuth, http: httpx.Client,
                 limiter: RateLimiter | None = None, sleep: Callable[[float], None] = time.sleep,
                 max_attempts: int = 5) -> None:
        if not company_id:
            raise ValueError("a Business Central company id is required; see companies()")
        self.tenant = tenant
        self.environment = environment
        self.company_id = company_id
        self.base = api_base(tenant, environment)
        self.auth = auth
        self.http = http
        # 6,000 per five minutes is 1,200 a minute; stay at half of it, shared by the tenant's companies.
        self.limiter = limiter or RateLimiter(per_minute=600, per_second=10)
        self.sleep = sleep
        self.max_attempts = max_attempts

    def url(self, path: str) -> str:
        return f"{self.base}/companies({self.company_id})/{path}"

    def get(self, path: str, params: dict | None = None) -> dict:
        return _request(self.http, self.auth, self.tenant, self.limiter, self.sleep, self.max_attempts,
                        self.url(path), params)

    def paged(self, path: str, params: dict | None = None) -> Iterator[dict]:
        url, query = self.url(path), params
        while url:
            body = _request(self.http, self.auth, self.tenant, self.limiter, self.sleep, self.max_attempts, url, query)
            yield from body.get("value") or []
            url, query = body.get("@odata.nextLink"), None  # the next link already carries the query

    def all(self, path: str, params: dict | None = None) -> list[dict]:
        return list(self.paged(path, params))


def companies(tenant: str, environment: str, auth: BusinessCentralAuth, http: httpx.Client,
              limiter: RateLimiter | None = None, sleep: Callable[[float], None] = time.sleep) -> list[dict]:
    """Every company in the environment the app can reach (``id``, ``name``, ``displayName``)."""
    url = f"{api_base(tenant, environment)}/companies"
    out: list[dict] = []
    limiter = limiter or RateLimiter(per_minute=600, per_second=10)
    while url:
        body = _request(http, auth, tenant, limiter, sleep, 5, url, None)
        out.extend(body.get("value") or [])
        url = body.get("@odata.nextLink")
    return out
