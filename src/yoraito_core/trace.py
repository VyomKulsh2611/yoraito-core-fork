"""A trace id that follows a request through the agent, the tool and the audit log.

The rules are simple: accept a plausible incoming id, otherwise mint one, keep it in a context
variable so no signature has to carry it, and put it on outbound requests. This is the same id the
evidence chain and the MCP audit can record, so a reviewer can join them.

ASGI only. No web framework is a dependency.
"""

from __future__ import annotations

import contextvars
import re
import uuid
from contextlib import contextmanager
from typing import Iterator, Mapping

_HEADER = "x-trace-id"
_TRACE = contextvars.ContextVar("yoraito_trace_id", default=None)
_HEX32 = re.compile(r"^[0-9a-f]{32}$")


def new_trace_id() -> str:
    return uuid.uuid4().hex


def is_valid_trace_id(value: object) -> bool:
    return isinstance(value, str) and bool(_HEX32.match(value.lower()))


def coerce_trace_id(value: object) -> str:
    return value.lower() if is_valid_trace_id(value) else new_trace_id()


def get_trace_id() -> str | None:
    return _TRACE.get()


def bind_trace_id(value: str | None = None) -> str:
    """Set the id for the current context and return it. The caller owns the lifetime."""
    trace_id = coerce_trace_id(value)
    _TRACE.set(trace_id)
    return trace_id


@contextmanager
def use_trace_id(value: str | None = None) -> Iterator[str]:
    trace_id = coerce_trace_id(value)
    token = _TRACE.set(trace_id)
    try:
        yield trace_id
    finally:
        _TRACE.reset(token)


def outbound_headers(extra: Mapping[str, str] | None = None) -> dict[str, str]:
    headers = dict(extra or {})
    trace_id = get_trace_id()
    if trace_id:
        headers[_HEADER] = trace_id
    return headers


def trace_id_from_headers(headers: Mapping[str, str]) -> str | None:
    for key, value in headers.items():
        if key.lower() == _HEADER and is_valid_trace_id(value):
            return value.lower()
    return None


def trace_id_from_asgi_scope(scope: Mapping) -> str | None:
    for raw_key, raw_value in scope.get("headers", []):
        if raw_key.decode("latin-1").lower() == _HEADER:
            value = raw_value.decode("latin-1")
            if is_valid_trace_id(value):
                return value.lower()
    return None


class TraceIdMiddleware:
    """ASGI middleware: bind the incoming trace id for the request and echo it back."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        trace_id = trace_id_from_asgi_scope(scope) or new_trace_id()

        async def send_with_header(message):
            if message.get("type") == "http.response.start":
                headers = list(message.get("headers", []))
                headers.append((_HEADER.encode(), trace_id.encode()))
                message["headers"] = headers
            await send(message)

        with use_trace_id(trace_id):
            await self.app(scope, receive, send_with_header)
