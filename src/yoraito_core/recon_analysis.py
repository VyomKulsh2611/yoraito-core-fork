"""Summarise a reconciliation and age its exceptions.

The matcher returns matches and unmatched ids. A reviewer needs three more things: how the matches
were made, which ones are weak enough to look at, and how old the open items are. This module is
shape-agnostic: it reads the result objects from either matcher.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, Mapping


def _number(value: Any) -> Decimal | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        return Decimal(str(value).replace(",", "").replace("$", "").strip())
    except InvalidOperation:
        return None


def _date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not value:
        return None
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%d/%m/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(str(value).strip()[:10], fmt).date()
        except ValueError:
            continue
    return None


@dataclass
class Analysis:
    matched: int = 0
    unmatched_left: int = 0
    unmatched_right: int = 0
    by_kind: dict[str, int] = field(default_factory=dict)
    scores: dict[str, int] = field(default_factory=dict)
    review_required: int = 0

    def to_dict(self) -> dict:
        return {
            "matched": self.matched,
            "unmatched_left": self.unmatched_left,
            "unmatched_right": self.unmatched_right,
            "by_kind": self.by_kind,
            "scores": self.scores,
            "review_required": self.review_required,
        }


def analyze(result: Any, review_threshold: float = 0.9) -> Analysis:
    """Read a ``matching.Result`` or ``matching_fields.FieldMatchResult``."""
    matches = list(getattr(result, "matches", []) or [])
    analysis = Analysis(
        matched=len(matches),
        unmatched_left=len(getattr(result, "unmatched_left", []) or []),
        unmatched_right=len(getattr(result, "unmatched_right", []) or []),
    )
    for match in matches:
        kind = getattr(match, "kind", "field")
        analysis.by_kind[kind] = analysis.by_kind.get(kind, 0) + 1
        score = float(getattr(match, "score", 0.0) or 0.0)
        bucket = "1.0" if score >= 0.999 else f"{int(score * 10) / 10:.1f}-{int(score * 10) / 10 + 0.1:.1f}"
        analysis.scores[bucket] = analysis.scores.get(bucket, 0) + 1
        if score < review_threshold:
            analysis.review_required += 1
    return analysis


@dataclass
class AgingBucket:
    label: str
    count: int
    amount: Decimal

    def to_dict(self) -> dict:
        return {"label": self.label, "count": self.count, "amount": format(self.amount, "f")}


@dataclass
class ExceptionAging:
    total: int
    amount: Decimal
    as_of: date
    buckets: list[AgingBucket]

    def to_dict(self) -> dict:
        return {"total": self.total, "amount": format(self.amount, "f"),
                "as_of": self.as_of.isoformat(), "buckets": [b.to_dict() for b in self.buckets]}


def age_exceptions(rows: Iterable[Mapping], date_key: str = "date", amount_key: str = "amount",
                   as_of: date | None = None, edges: tuple[int, ...] = (0, 30, 60, 90)) -> ExceptionAging:
    """Bucket open items by age. A row with no usable date goes to the oldest bucket."""
    as_of = as_of or date.today()
    bounds = list(edges)
    labels = [f"{bounds[i]}-{bounds[i + 1]}" for i in range(len(bounds) - 1)] + [f"{bounds[-1]}+"]
    counts = [0] * len(labels)
    totals = [Decimal("0")] * len(labels)
    total = Decimal("0")
    count = 0
    for row in rows:
        count += 1
        amount = _number(row.get(amount_key)) or Decimal("0")
        total += amount
        when = _date(row.get(date_key))
        if when is None:
            index = len(labels) - 1
        else:
            age = max(0, (as_of - when).days)
            index = len(labels) - 1
            for i in range(len(bounds) - 1):
                if bounds[i] <= age < bounds[i + 1]:
                    index = i
                    break
        counts[index] += 1
        totals[index] += amount
    return ExceptionAging(count, total, as_of,
                          [AgingBucket(labels[i], counts[i], totals[i]) for i in range(len(labels))])
