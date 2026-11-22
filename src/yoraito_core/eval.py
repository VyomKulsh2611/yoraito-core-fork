"""Record and replay model and tool calls, then grade the result.

A small harness, not a framework. Record a run once, replay it in a test with no network, and
compare the output field by field. The fixtures stay in the product's tests; the mechanism is here.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_MISSING = object()


class ReplayError(LookupError):
    pass


class Recorder:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._rows: list[dict] = []
        if self.path.exists():
            self._rows = [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def record(self, kind: str, key: str, value: Any) -> dict:
        row = {"kind": kind, "key": key, "value": value}
        self._rows.append(row)
        return row

    def save(self) -> Path:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("".join(json.dumps(row, default=str, sort_keys=True) + "\n" for row in self._rows),
                             encoding="utf-8")
        return self.path


class Replay:
    def __init__(self, source: str | Path | list[dict]) -> None:
        if isinstance(source, (str, Path)):
            rows = [json.loads(line) for line in Path(source).read_text(encoding="utf-8").splitlines() if line.strip()]
        else:
            rows = list(source)
        self._rows = list(rows)
        self.used: list[dict] = []

    def next(self, kind: str, key: str, default: Any = _MISSING) -> Any:
        for index, row in enumerate(self._rows):
            if row.get("kind") == kind and row.get("key") == key:
                self.used.append(row)
                return row.get("value")
        if default is not _MISSING:
            return default
        raise ReplayError(f"no recorded {kind}:{key}")


@dataclass
class GradeResult:
    ok: bool
    mismatches: list[str] = field(default_factory=list)


def grade(expected: Any, actual: Any, fields: list[str] | None = None) -> GradeResult:
    mismatches: list[str] = []
    if fields:
        for name in fields:
            want = expected.get(name) if isinstance(expected, dict) else getattr(expected, name, _MISSING)
            got = actual.get(name) if isinstance(actual, dict) else getattr(actual, name, _MISSING)
            if want != got:
                mismatches.append(f"{name}: expected {want!r}, got {got!r}")
    elif expected != actual:
        mismatches.append(f"expected {expected!r}, got {actual!r}")
    return GradeResult(not mismatches, mismatches)
