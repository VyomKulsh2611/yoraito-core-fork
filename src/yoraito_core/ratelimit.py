"""Client-side rate limiting per source account.

Intuit's published limits per company (realm) and app: 500 requests a minute
and 10 a second, with HTTP 429 and a 60-second wait when exceeded. Developers
report 429s below those numbers, so the defaults keep 10% headroom.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable


class RateLimiter:
    def __init__(
        self,
        per_minute: int = 450,
        per_second: int = 9,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.windows = ((60.0, per_minute), (1.0, per_second))
        self.clock = clock
        self.sleep = sleep
        self._calls: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def acquire(self, key: str) -> float:
        """Block until a call for ``key`` is allowed. Returns seconds waited."""
        waited = 0.0
        while True:
            with self._lock:
                now = self.clock()
                calls = self._calls[key]
                longest = self.windows[0][0]
                while calls and now - calls[0] >= longest:
                    calls.popleft()
                wait = 0.0
                for span, limit in self.windows:
                    recent = [t for t in calls if now - t < span]
                    if len(recent) >= limit:
                        wait = max(wait, span - (now - recent[-limit]))
                if wait <= 0:
                    calls.append(now)
                    return waited
            self.sleep(wait)
            waited += wait


class SqliteTokenBucket:
    """A token bucket shared by process and disk.

    Use it for a connector, a webhook or a local API when two processes can act for the same account.
    ``rate`` is tokens per second; ``burst`` is the bucket size. The bucket refills on read, so a
    crashed process does not lose the state.
    """

    def __init__(self, path: str, rate: float, burst: float, clock: Callable[[], float] = time.time) -> None:
        if rate <= 0 or burst <= 0:
            raise ValueError("rate and burst must be positive")
        self.path = str(path)
        self.rate = float(rate)
        self.burst = float(burst)
        self.clock = clock
        self._init()

    def _connect(self):
        import sqlite3
        connection = sqlite3.connect(self.path, timeout=5.0, isolation_level=None)
        connection.execute("PRAGMA busy_timeout=5000")
        return connection

    def _init(self) -> None:
        connection = self._connect()
        try:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS buckets (key TEXT PRIMARY KEY, tokens REAL NOT NULL, updated REAL NOT NULL)"
            )
        finally:
            connection.close()

    def allow(self, key: str, cost: float = 1.0) -> bool:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            now = self.clock()
            row = connection.execute("SELECT tokens, updated FROM buckets WHERE key = ?", (key,)).fetchone()
            tokens = min(self.burst, row[0] + (now - row[1]) * self.rate) if row else self.burst
            allowed = tokens >= cost
            if allowed:
                tokens -= cost
            connection.execute(
                "INSERT INTO buckets (key, tokens, updated) VALUES (?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET tokens = excluded.tokens, updated = excluded.updated",
                (key, tokens, now),
            )
            connection.execute("COMMIT")
            return allowed
        except Exception:
            connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def retry_after(self, key: str, cost: float = 1.0) -> float:
        connection = self._connect()
        try:
            now = self.clock()
            row = connection.execute("SELECT tokens, updated FROM buckets WHERE key = ?", (key,)).fetchone()
            tokens = min(self.burst, row[0] + (now - row[1]) * self.rate) if row else self.burst
            return 0.0 if tokens >= cost else (cost - tokens) / self.rate
        finally:
            connection.close()
