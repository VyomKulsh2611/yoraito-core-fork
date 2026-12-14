"""Business Central login: service-to-service (OAuth 2.0 client credentials) through Microsoft Entra ID.

Facts from Microsoft Learn, "Using Service to Service Authentication" (dynamics365/business-central/dev-itpro/
administration/automation-apis-using-s2s-authentication, checked 14 Dec 2026):

* token request: ``POST https://login.microsoftonline.com/<tenantId>/oauth2/v2.0/token``, form-encoded, with
  ``grant_type=client_credentials``, ``client_id``, ``client_secret`` and
  ``scope=https://api.businesscentral.dynamics.com/.default``;
* the Entra app gets the application permission ``API.ReadWrite.All``, and inside Business Central the app is
  registered on the "Microsoft Entra Applications" page with the permission sets it may use. Read-only access is
  granted there (for example ``D365 READ``), so this connector never needs write rights.

There is no user and no refresh token: the client id and secret are stored per Entra tenant in the secret store,
and an access token (about an hour) is cached in memory until a minute before it expires.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

import httpx

from ...secretstore import SecretStore

SCOPE = "https://api.businesscentral.dynamics.com/.default"
APP_ENTRY = "businesscentral:app:{tenant}"
EARLY = 60.0  # seconds before expiry a cached token is replaced


class BusinessCentralAuthError(Exception):
    """The token request was refused (wrong secret, app not consented, unknown tenant)."""


def token_url(tenant: str) -> str:
    if not tenant or "/" in tenant:
        raise ValueError("an Entra tenant id or domain is required, e.g. contoso.onmicrosoft.com")
    return f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"


@dataclass(frozen=True)
class BusinessCentralApp:
    tenant: str          # Entra tenant id (GUID) or domain
    client_id: str
    client_secret: str


def save_app(store: SecretStore, app: BusinessCentralApp) -> None:
    store.set(APP_ENTRY.format(tenant=app.tenant), json.dumps({"client_id": app.client_id,
                                                              "client_secret": app.client_secret}))


def load_app(store: SecretStore, tenant: str) -> BusinessCentralApp | None:
    raw = store.get(APP_ENTRY.format(tenant=tenant))
    if not raw:
        return None
    body = json.loads(raw)
    return BusinessCentralApp(tenant, body["client_id"], body["client_secret"])


class BusinessCentralAuth:
    def __init__(self, store: SecretStore, http: httpx.Client, clock: Callable[[], float] = time.time) -> None:
        self.store = store
        self.http = http
        self.clock = clock
        self._tokens: dict[str, tuple[str, float]] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    def _lock(self, tenant: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(tenant, threading.Lock())

    def invalidate_access(self, tenant: str) -> None:
        self._tokens.pop(tenant, None)

    def access_token(self, tenant: str) -> str:
        with self._lock(tenant):
            cached = self._tokens.get(tenant)
            now = self.clock()
            if cached and cached[1] - EARLY > now:
                return cached[0]
            app = load_app(self.store, tenant)
            if app is None:
                raise BusinessCentralAuthError(f"no Business Central app is saved for tenant {tenant}; save_app() first")
            response = self.http.post(token_url(tenant), data={
                "grant_type": "client_credentials", "client_id": app.client_id, "client_secret": app.client_secret,
                "scope": SCOPE}, timeout=60.0)
            try:
                body = response.json()
            except ValueError:
                body = {}
            if response.status_code != 200 or not body.get("access_token"):
                code = body.get("error") or response.status_code
                # Entra's error_description names the cause (AADSTS7000215 wrong secret, ...); it carries no secret.
                detail = str(body.get("error_description") or response.reason_phrase or "")[:300]
                raise BusinessCentralAuthError(f"Entra refused the token request ({code}): {detail}")
            token = str(body["access_token"])
            self._tokens[tenant] = (token, now + float(body.get("expires_in") or 3600))
            return token
