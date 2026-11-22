"""URL and address checks for connectors, webhooks and the local API.

The rule: do not let a user-supplied URL make the process fetch a private address, a loopback, a
cloud metadata endpoint or a file. The checks are pure; resolving a hostname is optional and the
caller should re-check the connected address, because DNS can change between the check and the call.

No dependency on httpx. Use this before handing a URL to any client.
"""

from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass
from urllib.parse import urlsplit

_BLOCKED_HOSTS = {
    "localhost", "localhost.localdomain",
    "metadata", "metadata.google.internal", "instance-data", "instance-data.ec2.internal",
    "kubernetes.default", "kubernetes.default.svc",
}
_ALLOWED_SCHEMES = ("http", "https")


class BlockedUrl(ValueError):
    pass


@dataclass(frozen=True)
class UrlCheck:
    url: str
    scheme: str
    host: str
    is_ip: bool
    allowed: bool
    reason: str

    def require(self) -> None:
        if not self.allowed:
            raise BlockedUrl(f"{self.host}: {self.reason}")


def _address(host: str):
    try:
        return ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return None


def is_blocked_ip(value: str) -> bool:
    address = _address(value)
    if address is None:
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return any((
        address.is_private,
        address.is_loopback,
        address.is_link_local,
        address.is_multicast,
        address.is_reserved,
        address.is_unspecified,
    )) or address in ipaddress.ip_network("100.64.0.0/10")


def _resolved_blocked(host: str, port: int | None) -> str | None:
    try:
        infos = socket.getaddrinfo(host, port or 0, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        return None
    for info in infos:
        address = info[4][0]
        if is_blocked_ip(address):
            return f"resolves to a blocked address ({address})"
    return None


def check_url(url: str, allow_private: bool = False, allowed_schemes: tuple[str, ...] = _ALLOWED_SCHEMES,
              resolve: bool = False) -> UrlCheck:
    if not isinstance(url, str) or not url.strip():
        return UrlCheck(str(url), "", "", False, False, "empty URL")
    parts = urlsplit(url.strip())
    scheme = (parts.scheme or "").lower()
    host = (parts.hostname or "").lower()
    if scheme not in allowed_schemes:
        return UrlCheck(url, scheme, host, False, False, f"scheme {scheme or '(none)'!r} is not allowed")
    if not host:
        return UrlCheck(url, scheme, host, False, False, "no host")
    if parts.username or parts.password:
        return UrlCheck(url, scheme, host, False, False, "credentials in the URL")
    if allow_private:
        return UrlCheck(url, scheme, host, _address(host) is not None, True, "private addresses allowed")

    address = _address(host)
    if address is not None:
        if is_blocked_ip(host):
            return UrlCheck(url, scheme, host, True, False, "private, loopback, link-local or reserved address")
        return UrlCheck(url, scheme, host, True, True, "public address")
    if host in _BLOCKED_HOSTS or host.endswith(".localhost") or host.endswith(".internal"):
        return UrlCheck(url, scheme, host, False, False, "internal hostname")
    if resolve:
        reason = _resolved_blocked(host, parts.port)
        if reason:
            return UrlCheck(url, scheme, host, False, False, reason)
    return UrlCheck(url, scheme, host, False, True, "ok")


def guard_url(url: str, **kwargs) -> UrlCheck:
    result = check_url(url, **kwargs)
    result.require()
    return result


def same_origin(a: str, b: str) -> bool:
    left, right = urlsplit(a), urlsplit(b)
    def norm(parts):
        port = parts.port or (443 if parts.scheme == "https" else 80)
        return (parts.scheme.lower(), (parts.hostname or "").lower(), port)
    return norm(left) == norm(right)


class GuardedClient:
    """An httpx client that refuses a blocked URL before it connects.

    The check runs on every request and, by default, resolves the hostname immediately before the
    call. A DNS answer can still change between the check and the connection; for a hardened
    deployment, pin the resolved address or add a transport that inspects the connected peer.
    """

    def __init__(self, allow_private: bool = False, resolve: bool = True, client=None,
                 timeout: float = 30.0) -> None:
        self.allow_private = allow_private
        self.resolve = resolve
        self.timeout = timeout
        self._client = client

    def _get_client(self):
        if self._client is None:
            import httpx
            self._client = httpx.Client(timeout=self.timeout)
        return self._client

    def request(self, method: str, url: str, **kwargs):
        check_url(url, allow_private=self.allow_private, resolve=self.resolve).require()
        return self._get_client().request(method, url, **kwargs)

    def get(self, url: str, **kwargs):
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs):
        return self.request("POST", url, **kwargs)

    def close(self) -> None:
        if self._client is not None and hasattr(self._client, "close"):
            self._client.close()

    def __enter__(self) -> "GuardedClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
