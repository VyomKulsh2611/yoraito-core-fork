"""NetSuite login: OAuth 2.0 authorization code grant with PKCE, as a public client.

Facts from Oracle's NetSuite Help Center (docs.oracle.com/en/cloud/saas/netsuite/ns-online-help,
checked 11 Nov 2026):

* Step One, the authorize request (section_158081944642.html): ``GET
  https://<accountID>.app.netsuite.com/app/login/oauth2/authorize.nl`` with
  ``response_type=code``, ``client_id``, ``redirect_uri``, ``scope``
  (``restlets``, ``rest_webservices``, ``suite_analytics``; ``mcp`` only on its
  own), ``state`` (22 to 1,024 printable ASCII characters, unique per flow) and
  ``code_challenge`` with ``code_challenge_method=S256`` (``plain`` is refused
  since 2020.2). PKCE is required for public clients, and from 2027.1 for every
  new integration. The redirect carries ``code``, ``state``, ``role``,
  ``entity`` and ``company`` (the account id).
* Step Two, the token request (section_158081952044.html): ``POST
  https://<accountID>.suitetalk.api.netsuite.com/services/rest/auth/oauth2/v1/token``,
  form-encoded, with ``code``, ``redirect_uri``, ``grant_type`` and
  ``code_verifier``. Confidential clients authenticate with HTTP Basic
  ``client_id:client_secret``; a public client may instead send ``client_id``
  in the body and no Authorization header. Access tokens are JWTs valid for 60
  minutes (``expires_in`` is always 3600). A confidential client's refresh
  token is valid for seven days.
* Refresh (section_158082518856.html): ``grant_type=refresh_token``. For public
  clients the response carries a new access token *and* a new refresh token;
  the refresh token is one-time use and valid 48 hours by default (1 to 720
  hours, set on the integration record). An expired refresh token answers
  ``invalid_grant`` and the user must log in again. The docs do not say that a
  confidential client's refresh token rotates.
* Integration record (section_157771733782.html): "Public Client" is a
  checkbox; it enables "Refresh Token Validity" (default 48 hours) and "Maximum
  Time For Token Rotation" (default 168 hours, at most 720), after which the
  user must authenticate again. Redirect URIs must be ``https://`` or a custom
  scheme such as ``myapp://callback``; ``http://`` is not supported, so the
  daemon's ``http://127.0.0.1`` callback cannot be registered directly.
* Revoke (section_161071224088.html): ``POST .../oauth2/v1/revoke`` with
  ``token=<refresh token>``, client authentication as for the token endpoint.
* Account-specific domains (section_1498251763.html): the domain contains the
  account id; a sandbox id such as ``123456_SB1`` becomes ``123456-sb1`` (the
  underscore turns into a hyphen, letters into lower case). Oracle advises
  reading the domains from Setup > Company > Company Information > Company
  URLs rather than constructing them; the OAuth pages themselves give the
  ``<accountID>`` patterns used here.

Why PKCE and a public client: NetSuite documents public clients, so a desktop
app can log in without holding a client secret and without Yoraito's hosted
token exchange (which QuickBooks needs because Intuit has no public clients).
A public client's refresh token rotates on every refresh, so the new one is
stored before the access token is used, as for Xero. A bring-your-own
*confidential* integration record also works: pass ``client_secret`` and the
daemon authenticates with HTTP Basic. Either way the user logs in again at
least weekly by default (seven days for confidential clients, the
integration record's maximum rotation time for public ones).

Because ``http://`` redirects are refused, the redirect URI is an https page
that forwards ``code``/``state``/``company`` to the daemon on 127.0.0.1 (the
``state`` carries the port, see :mod:`yoraito_core.oauth.state`), or a custom
URL scheme the desktop app registers. With PKCE the forwarded code is useless
without the verifier, which never leaves the daemon.

One login (a user, role and account) serves every subsidiary of the account,
so tokens are stored per account. Refresh tokens are in the keychain, access
tokens in memory only.
"""

from __future__ import annotations

import base64
import json
import re
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from urllib.parse import urlencode, urlsplit

import httpx

from ...secretstore import SecretStore

SCOPE = "rest_webservices"
EXPIRY_MARGIN_SECONDS = 300
PUBLIC_REFRESH_SECONDS = 48 * 3600          # default "Refresh Token Validity"
CONFIDENTIAL_REFRESH_SECONDS = 7 * 24 * 3600  # "valid for seven days"
# Production ids are digits (or letters and digits for test drives and
# developer accounts); sandboxes and Release Preview add _SB1, _SB2, _RP.
_ACCOUNT_ID = re.compile(r"^[A-Z0-9]{1,32}(?:_[A-Z0-9]{1,8})?$")
_SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*$")


class NetSuiteAuthError(Exception):
    """Login or refresh failed. Messages never include token values."""


def normalize_account_id(value: str) -> str:
    """The account id as NetSuite shows it (``1234567``, ``1234567_SB1``).

    Checked before any URL is built from it, so nothing but letters, digits and
    one underscore suffix can end up in a host name.
    """
    account = (value or "").strip().upper()
    if not _ACCOUNT_ID.match(account):
        raise NetSuiteAuthError(f"not a NetSuite account id: {value!r}")
    return account


def domain_label(account_id: str) -> str:
    """The host label of the account-specific domain: ``1234567_SB1`` -> ``1234567-sb1``."""
    return normalize_account_id(account_id).lower().replace("_", "-")


def app_base(account_id: str) -> str:
    return f"https://{domain_label(account_id)}.app.netsuite.com"


def api_base(account_id: str) -> str:
    return f"https://{domain_label(account_id)}.suitetalk.api.netsuite.com"


def token_url(account_id: str) -> str:
    return f"{api_base(account_id)}/services/rest/auth/oauth2/v1/token"


def revoke_url(account_id: str) -> str:
    return f"{api_base(account_id)}/services/rest/auth/oauth2/v1/revoke"


def check_redirect_uri(uri: str) -> str:
    """NetSuite accepts ``https://`` or a custom scheme, never ``http://``."""
    scheme = urlsplit(uri or "").scheme.lower()
    if scheme == "https" or (scheme and scheme != "http" and _SCHEME.match(scheme)):
        return uri
    raise NetSuiteAuthError("NetSuite redirect URIs must be https:// or a custom scheme; http:// is not supported")


def authorize_url(account_id: str, client_id: str, redirect_uri: str, state: str, code_challenge: str,
                  scope: str = SCOPE, prompt: str | None = None) -> str:
    if not 22 <= len(state) <= 1024 or not state.isascii() or not state.isprintable():
        raise NetSuiteAuthError("state must be 22-1024 printable ASCII characters")
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": check_redirect_uri(redirect_uri),
        "scope": scope,
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    if prompt:
        params["prompt"] = prompt
    return f"{app_base(account_id)}/app/login/oauth2/authorize.nl?" + urlencode(params)


def jwt_claims(token: str) -> dict:
    """Claims of a NetSuite JWT, unverified: used only for its expiry and to name the login."""
    try:
        payload = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError):
        return {}
    return claims if isinstance(claims, dict) else {}


@dataclass
class NetSuiteLogin:
    """What is kept per NetSuite account. Only ``refresh_token`` is secret."""

    account_id: str
    refresh_token: str
    refresh_expires_at: float
    client_id: str
    client_type: str  # "public" (PKCE, rotating refresh tokens) or "confidential"
    role: str = ""
    entity: str = ""


class NetSuiteAuth:
    """Refresh tokens in the keychain (one per account), access tokens in memory."""

    def __init__(self, client_id: str, store: SecretStore, http: httpx.Client, client_secret: str | None = None,
                 clock: Callable[[], float] = time.time) -> None:
        self.client_id = client_id
        self._client_secret = client_secret
        self.store = store
        self.http = http
        self.clock = clock
        self._access: dict[str, tuple[str, float]] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    @property
    def client_type(self) -> str:
        return "confidential" if self._client_secret else "public"

    @staticmethod
    def _entry(account_id: str) -> str:
        return f"netsuite:{account_id}:login"

    def _post(self, url: str, data: dict) -> httpx.Response:
        if self._client_secret:
            basic = base64.b64encode(f"{self.client_id}:{self._client_secret}".encode()).decode()
            headers = {"Authorization": f"Basic {basic}"}
        else:
            # Public client: no Authorization header, client_id in the body.
            data = {**data, "client_id": self.client_id}
            headers = {}
        return self.http.post(url, data=data, headers={"Accept": "application/json", **headers})

    def _post_token(self, account_id: str, data: dict) -> dict:
        response = self._post(token_url(account_id), data)
        try:
            body = response.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        if response.status_code != 200 or "access_token" not in body:
            error = str(body.get("error") or "")
            if error == "invalid_grant":
                raise NetSuiteAuthError("NetSuite refused the code or refresh token (invalid_grant: expired, "
                                        "already used, or the verifier did not match); connect again")
            raise NetSuiteAuthError(f"NetSuite token endpoint returned {response.status_code} {error}".strip())
        return body

    def _refresh_expiry(self, refresh_token: str, now: float) -> float:
        exp = jwt_claims(refresh_token).get("exp")
        if isinstance(exp, (int, float)) and exp > now:
            return float(exp)
        return now + (CONFIDENTIAL_REFRESH_SECONDS if self._client_secret else PUBLIC_REFRESH_SECONDS)

    def _save(self, login: NetSuiteLogin) -> None:
        self.store.set(self._entry(login.account_id), json.dumps(asdict(login)))

    def exchange_code(self, account_id: str, code: str, verifier: str, redirect_uri: str,
                      company: str | None = None) -> NetSuiteLogin:
        """Trade the redirect's code for tokens at the account's own token endpoint.

        ``company`` is the redirect's account id; it must be the account the
        login was started for, or nothing is sent.
        """
        account = normalize_account_id(account_id)
        if company and normalize_account_id(company) != account:
            raise NetSuiteAuthError(f"NetSuite signed in to account {company!r}, not {account}")
        body = self._post_token(account, {"grant_type": "authorization_code", "code": code,
                                          "redirect_uri": check_redirect_uri(redirect_uri),
                                          "code_verifier": verifier})
        if not body.get("refresh_token"):
            raise NetSuiteAuthError("NetSuite returned no refresh token")
        now = self.clock()
        role, _, entity = str(jwt_claims(body["access_token"]).get("sub") or "").partition(";")
        login = NetSuiteLogin(account_id=account, refresh_token=body["refresh_token"],
                              refresh_expires_at=self._refresh_expiry(body["refresh_token"], now),
                              client_id=self.client_id, client_type=self.client_type, role=role, entity=entity)
        self._save(login)
        self._access[account] = (body["access_token"], now + float(body.get("expires_in", 3600)))
        return login

    def login(self, account_id: str) -> NetSuiteLogin | None:
        raw = self.store.get(self._entry(normalize_account_id(account_id)))
        return NetSuiteLogin(**json.loads(raw)) if raw else None

    def invalidate_access(self, account_id: str) -> None:
        self._access.pop(normalize_account_id(account_id), None)

    def _lock(self, account_id: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(account_id, threading.Lock())

    def access_token(self, account_id: str) -> str:
        account = normalize_account_id(account_id)
        with self._lock(account):
            cached = self._access.get(account)
            now = self.clock()
            if cached and cached[1] - EXPIRY_MARGIN_SECONDS > now:
                return cached[0]
            login = self.login(account)
            if login is None:
                raise NetSuiteAuthError(f"NetSuite account {account} is not connected")
            if login.refresh_expires_at <= now:
                raise NetSuiteAuthError(f"the NetSuite login for {account} expired; connect again")
            body = self._post_token(account, {"grant_type": "refresh_token", "refresh_token": login.refresh_token})
            new_refresh = body.get("refresh_token")
            if new_refresh and new_refresh != login.refresh_token:
                # Public clients: the old refresh token is spent. Store the new one first.
                login.refresh_token = new_refresh
                login.refresh_expires_at = self._refresh_expiry(new_refresh, now)
                self._save(login)
            self._access[account] = (body["access_token"], now + float(body.get("expires_in", 3600)))
            return body["access_token"]

    def revoke(self, account_id: str) -> None:
        account = normalize_account_id(account_id)
        login = self.login(account)
        if login is None:
            return
        self._post(revoke_url(account), {"token": login.refresh_token})
        self.store.delete(self._entry(account))
        self._access.pop(account, None)
