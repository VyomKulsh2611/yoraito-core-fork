"""A JSONL run log with redaction, rotation and a small digest.

Different from the evidence chain: this is operational. It records what a run did, in order, so a
support engineer can see it. It is redacted, it rotates, and it is not a proof of integrity. Use
`yoraito_core.evidence` when integrity matters.
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .redact import redact_payload
from .trace import get_trace_id


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class RunLog:
    def __init__(self, path: str | Path, redact: bool = True, max_bytes: int = 10_000_000) -> None:
        self.path = Path(path)
        self.redact = redact
        self.max_bytes = max_bytes

    def _rotate(self) -> None:
        if self.max_bytes and self.path.exists() and self.path.stat().st_size >= self.max_bytes:
            backup = self.path.with_suffix(self.path.suffix + ".1")
            if backup.exists():
                backup.unlink()
            self.path.rename(backup)

    def emit(self, kind: str, **fields: Any) -> dict:
        entry = {"at": _now(), "trace_id": get_trace_id(), "kind": kind,
                 **dict(fields)}
        if self.redact:
            entry = redact_payload(entry)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._rotate()
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, sort_keys=True, default=str) + "\n")
        return entry

    def entries(self, limit: int | None = None) -> list[dict]:
        if not self.path.exists():
            return []
        rows = [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines() if line.strip()]
        return rows[-limit:] if limit else rows

    def digest(self) -> dict:
        rows = self.entries()
        by_kind = Counter(row.get("kind", "?") for row in rows)
        errors = sum(1 for row in rows if row.get("kind") == "error" or row.get("error"))
        return {"events": len(rows), "by_kind": dict(by_kind), "errors": errors}
