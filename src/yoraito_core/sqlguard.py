"""Checks for read-only SQL.

The MCP server already runs SQL through a read-only connection. This is the earlier gate: one
statement, a SELECT or WITH, no data-changing keyword, no multiple statements, and no file access.
It complements the database-level guard rather than replacing it.
"""

from __future__ import annotations

import re

_COMMENT = re.compile(r"(--[^\n]*|/\*.*?\*/)", re.DOTALL)
_WRITE = re.compile(
    r"\b(insert|update|delete|merge|drop|alter|create|truncate|grant|revoke|attach|detach|copy|call|execute|vacuum|reindex)\b",
    re.IGNORECASE,
)
_DATE_LITERAL = re.compile(r"'(?P<date>\d{4}-\d{2}-\d{2})'")


class SqlNotAllowed(ValueError):
    pass


def strip_comments(sql: str) -> str:
    return _COMMENT.sub(" ", sql or "")


def is_single_statement(sql: str, dialect: str | None = None, use_parser: bool = False) -> bool:
    if use_parser:
        expressions = _parse(sql, dialect)
        return expressions is not None and len(expressions) == 1
    body = strip_comments(sql).strip()
    if not body:
        return False
    trimmed = body[:-1] if body.endswith(";") else body
    return ";" not in trimmed


def _parse(sql: str, dialect: str | None):
    try:
        import sqlglot
    except ImportError:
        return None
    try:
        return [expression for expression in sqlglot.parse(sql, read=dialect) if expression is not None]
    except Exception:
        return None


def is_select_only(sql: str, dialect: str | None = None, use_parser: bool = False) -> bool:
    if use_parser:
        expressions = _parse(sql, dialect)
        if expressions is None or len(expressions) != 1:
            return False
        try:
            from sqlglot import exp
        except ImportError:
            return False
        return isinstance(expressions[0], (exp.Select, exp.Union, exp.Subquery))
    body = strip_comments(sql).strip()
    if not body:
        return False
    lowered = body.lower()
    if lowered.startswith("("):
        body = body.lstrip("(").lstrip()
        lowered = body.lower()
    if not (lowered.startswith("select") or lowered.startswith("with")):
        return False
    return not _WRITE.search(body)


def ensure_read_only(sql: str, dialect: str | None = None, use_parser: bool = False) -> str:
    if not is_single_statement(sql, dialect=dialect, use_parser=use_parser):
        raise SqlNotAllowed("only one statement is allowed")
    if not is_select_only(sql, dialect=dialect, use_parser=use_parser):
        raise SqlNotAllowed("only SELECT or WITH queries are allowed")
    return sql


def period_literals(sql: str) -> list[str]:
    return [m.group("date") for m in _DATE_LITERAL.finditer(sql or "")]


def is_period_bound(sql: str, period_start: str, period_end: str) -> bool:
    text = sql or ""
    return period_start in text and period_end in text
