"""An idempotency store for writes and runs.

A retried request must not post the same journal entry twice. The caller supplies a stable key
(request id, sync id, message id); the store returns the first result for every repeat.

SQLite, JSON values, optional TTL. Safe across processes.
"""

from __future__ import annotations

import json
import sqlite3
import time
from typing import Any, Callable

_MISSING = object()


class IdempotencyStore:
    def __init__(self, path: str, clock: Callable[[], float] = time.time) -> None:
        self.path = str(path)
        self.clock = clock
        self._init()

    def _connect(self):
        connection = sqlite3.connect(self.path, timeout=5.0, isolation_level=None)
        connection.execute("PRAGMA busy_timeout=5000")
        return connection

    def _init(self) -> None:
        connection = self._connect()
        try:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS idempotency (key TEXT PRIMARY KEY, value TEXT NOT NULL, created REAL NOT NULL)"
            )
        finally:
            connection.close()

    def has(self, key: str) -> bool:
        connection = self._connect()
        try:
            return connection.execute("SELECT 1 FROM idempotency WHERE key = ?", (key,)).fetchone() is not None
        finally:
            connection.close()

    def get(self, key: str, default: Any = _MISSING) -> Any:
        connection = self._connect()
        try:
            row = connection.execute("SELECT value FROM idempotency WHERE key = ?", (key,)).fetchone()
        finally:
            connection.close()
        if row is None:
            if default is _MISSING:
                raise KeyError(key)
            return default
        return json.loads(row[0])

    def put(self, key: str, value: Any) -> None:
        connection = self._connect()
        try:
            connection.execute(
                "INSERT INTO idempotency (key, value, created) VALUES (?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value, created = excluded.created",
                (key, json.dumps(value, default=str), self.clock()),
            )
        finally:
            connection.close()

    def delete(self, key: str) -> None:
        connection = self._connect()
        try:
            connection.execute("DELETE FROM idempotency WHERE key = ?", (key,))
        finally:
            connection.close()

    def run(self, key: str, function: Callable[[], Any], ttl: float | None = None) -> Any:
        """Return the stored result, or run the function once and store it.

        An exception is not stored, so a retry can try again.
        """
        if self.has(key):
            connection = self._connect()
            try:
                row = connection.execute("SELECT value, created FROM idempotency WHERE key = ?", (key,)).fetchone()
            finally:
                connection.close()
            if row and (ttl is None or self.clock() - row[1] < ttl):
                return json.loads(row[0])
            self.delete(key)
        value = function()
        self.put(key, value)
        return value
