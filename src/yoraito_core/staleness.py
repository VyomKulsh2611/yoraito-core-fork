"""Has an approved set changed since a run applied it?

A run records the ids it used and a fingerprint of each one. Later, an approval is edited, a record
is added or removed, and the run no longer reflects what was signed off. This module answers that
question without a database.

Missing information is never stale by default. A run linked before fingerprints existed carries ids
only; for it, only a different id set counts.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping


def canonical_json(value: Any) -> str:
    if value is None or not isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if isinstance(value, list):
        return "[" + ",".join(canonical_json(item) for item in value) + "]"
    return "{" + ",".join(
        f"{json.dumps(str(key))}:{canonical_json(value[key])}"
        for key in sorted(value) if value[key] is not None
    ) + "}"


def fingerprint(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def set_fingerprint(items: Iterable[Mapping], id_key: str = "id") -> tuple[str, dict[str, str]]:
    hashes = {str(item[id_key]): fingerprint(item) for item in items if item.get(id_key) is not None}
    ordered = "|".join(sorted(hashes.values()))
    return hashlib.sha256(ordered.encode("utf-8")).hexdigest(), hashes


@dataclass
class StalenessResult:
    stale: bool
    reason: str | None = None
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    content: str = "known"


def compare_sets(applied_ids: Iterable[str] | None, applied_hashes: Mapping[str, str] | None,
                 current: list[Mapping], id_key: str = "id") -> StalenessResult:
    if applied_ids is None:
        return StalenessResult(False, None, content="unknown")
    applied = {str(x) for x in applied_ids}
    current_map = {str(item[id_key]): item for item in current if item.get(id_key) is not None}
    current_ids = set(current_map)
    added = sorted(current_ids - applied)
    removed = sorted(applied - current_ids)
    changed: list[str] = []
    content = "known"
    if applied_hashes is not None:
        for item_id in sorted(current_ids & applied):
            if fingerprint(current_map[item_id]) != applied_hashes.get(item_id):
                changed.append(item_id)
    else:
        content = "unknown"
    stale = bool(added or removed or changed)
    reason = None
    if stale:
        parts = []
        if removed:
            parts.append(f"{len(removed)} removed")
        if added:
            parts.append(f"{len(added)} added")
        if changed:
            parts.append(f"{len(changed)} changed")
        reason = "approved set changed: " + ", ".join(parts)
    return StalenessResult(stale, reason, added, removed, changed, content)
