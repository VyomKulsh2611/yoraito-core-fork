"""Account mapping with explicit precedence and deterministic suggestions.

A group chart is built from layers: a standard chart, an entity's mapping, a client override. Later
layers win, and every result says which layer supplied it. Suggestions use code, then name, then a
similarity score, so a reviewer confirms rather than guesses.
"""

from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Iterable, Mapping


@dataclass(frozen=True)
class ResolvedAccount:
    source_account: str
    standard_account: str
    layer: str
    category: str | None = None


def resolve_mappings(layers: Iterable[tuple[str, Mapping[str, str]]],
                     categories: Mapping[str, str] | None = None) -> dict[str, ResolvedAccount]:
    resolved: dict[str, ResolvedAccount] = {}
    for layer_name, mapping in layers:
        for source, standard in mapping.items():
            resolved[str(source)] = ResolvedAccount(
                source_account=str(source),
                standard_account=str(standard),
                layer=layer_name,
                category=(categories or {}).get(str(standard)),
            )
    return resolved


def categories_of(resolved: Mapping[str, ResolvedAccount]) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for account in resolved.values():
        if account.category:
            out.setdefault(account.category, set()).add(account.standard_account)
    return out


def suggest_mapping(source_code: str, source_name: str,
                    standard: Mapping[str, str], threshold: float = 0.62) -> tuple[str | None, float, str]:
    """Return ``(standard_code, score, reason)``. Deterministic and explainable."""
    if source_code in standard:
        return source_code, 1.0, "same code"
    code_key = source_code.lower().strip()
    for code, name in standard.items():
        if code.lower() == code_key:
            return code, 1.0, "same code, different case"
    name_key = (source_name or "").lower().strip()
    if name_key:
        for code, name in standard.items():
            if name.lower().strip() == name_key:
                return code, 0.99, "same name"
    best_code, best_score = None, 0.0
    for code, name in standard.items():
        score = SequenceMatcher(None, name_key, name.lower().strip()).ratio() if name_key else 0.0
        if score > best_score:
            best_code, best_score = code, score
    if best_code and best_score >= threshold:
        return best_code, round(best_score, 3), "similar name"
    return None, round(best_score, 3), "no suggestion"
