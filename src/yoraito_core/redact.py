"""Redaction for logs, prompts, evidence and error messages.

The tools handle financial data and credentials. A log line, a model prompt or a crash report must
not become the leak. This module is deliberately pattern-based and boring: known token shapes, known
secret field names, and a few PII forms. It does not try to understand the document.

Amounts and dates are left alone. A credit card number is only redacted when it passes the Luhn
check, so ordinary figures survive.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

_PLACEHOLDER = "[REDACTED]"

_PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----", re.DOTALL)
_BEARER = re.compile(r"(?i)\b(bearer\s+)([A-Za-z0-9._~+/=-]{10,})")
_SECRET_ASSIGN = re.compile(
    r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|apikey|client[_-]?secret|access[_-]?key|private[_-]?key)\b"
    r"(\s*[:=]\s*)([\"']?)([^\s\"',;}]{4,})"
)
_TOKEN_PATTERNS = [
    re.compile(r"\bsk-(?:live|test|proj)-[A-Za-z0-9_-]{10,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
]
_SSN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE = re.compile(r"(?<!\d)(?:\+\d{1,3}[\s.-]?)?(?:\(\d{3}\)|\d{3})[\s.-]?\d{3}[\s.-]?\d{4}(?!\d)")
_CARD = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")

DEFAULT_SECRET_KEYS = frozenset({
    "password", "passwd", "pwd", "secret", "token", "access_token", "refresh_token",
    "api_key", "apikey", "client_secret", "access_key", "private_key", "authorization",
    "credential", "credentials", "session", "cookie", "set-cookie",
})


def _normalise_key(key: str) -> str:
    return re.sub(r"[^a-z0-9]", "_", (key or "").lower()).strip("_")


def _luhn(number: str) -> bool:
    digits = [int(ch) for ch in number if ch.isdigit()]
    if not 13 <= len(digits) <= 19:
        return False
    checksum = 0
    parity = len(digits) % 2
    for index, digit in enumerate(digits):
        if index % 2 == parity:
            digit *= 2
            if digit > 9:
                digit -= 9
        checksum += digit
    return checksum % 10 == 0


@dataclass(frozen=True)
class RedactionPolicy:
    secret_keys: frozenset[str] = field(default_factory=lambda: DEFAULT_SECRET_KEYS)
    redact_email: bool = True
    redact_phone: bool = False
    redact_card: bool = True
    redact_ssn: bool = True
    placeholder: str = _PLACEHOLDER

    def is_secret_key(self, key: str) -> bool:
        return _normalise_key(key) in self.secret_keys


DEFAULT_POLICY = RedactionPolicy()


def _card_sub(match: re.Match) -> str:
    return "[REDACTED:CARD]" if _luhn(match.group(0)) else match.group(0)


def redact_text(text: str | None, policy: RedactionPolicy = DEFAULT_POLICY) -> str | None:
    if not text:
        return text
    out = str(text)
    out = _PRIVATE_KEY.sub("[REDACTED:PRIVATE_KEY]", out)
    out = _BEARER.sub(lambda m: m.group(1) + "[REDACTED:TOKEN]", out)
    out = _SECRET_ASSIGN.sub(lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}[REDACTED]", out)
    for pattern in _TOKEN_PATTERNS:
        out = pattern.sub("[REDACTED:TOKEN]", out)
    if policy.redact_ssn:
        out = _SSN.sub("[REDACTED:SSN]", out)
    if policy.redact_card:
        out = _CARD.sub(_card_sub, out)
    if policy.redact_email:
        out = _EMAIL.sub("[REDACTED:EMAIL]", out)
    if policy.redact_phone:
        out = _PHONE.sub("[REDACTED:PHONE]", out)
    return out


def redact_payload(value: Any, policy: RedactionPolicy = DEFAULT_POLICY, key: str | None = None) -> Any:
    """Redact a JSON-like structure, by key name and by value pattern."""
    if key is not None and policy.is_secret_key(key) and not isinstance(value, (dict, list, tuple)):
        return policy.placeholder
    if isinstance(value, dict):
        return {k: redact_payload(v, policy, str(k)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_payload(v, policy) for v in value]
    if isinstance(value, str):
        return redact_text(value, policy)
    return value


def redact_headers(headers: dict[str, str], policy: RedactionPolicy = DEFAULT_POLICY) -> dict[str, str]:
    return {k: (policy.placeholder if policy.is_secret_key(k) else redact_text(v, policy)) for k, v in headers.items()}
