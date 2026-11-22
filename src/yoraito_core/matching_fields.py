"""Match two arbitrary record sets by describing the fields to compare.

``yoraito_core.matching`` is the amount-based default. This module is the general one: you name the
fields, give each a getter and a scorer, and say which are required. It knows nothing about bank
statements, invoices or a particular file shape.

    fields = [
        FieldRule("amount", key("amount"), numeric_tolerance(abs_tol="0.01"), weight=2, required=True),
        FieldRule("date", key("date"), date_window(3)),
        FieldRule("description", key("memo"), text_similarity()),
    ]
    result = FieldMatcher(fields).match(left, right)

The output carries the score per field, so a reviewer can see why a pair matched.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher
from typing import Any, Callable, Iterable, Mapping


def key(name: str) -> Callable[[Any], Any]:
    """A getter for a dictionary key, falling back to an attribute."""
    def get(item: Any) -> Any:
        if isinstance(item, Mapping):
            return item.get(name)
        return getattr(item, name, None)
    return get


def _text(value: Any) -> str:
    return " ".join(str(value or "").lower().split())


def exact(expected: Any = None) -> Callable[[Any, Any], float]:
    def scorer(a: Any, b: Any) -> float:
        return 1.0 if a == b else 0.0
    return scorer


def text_similarity(minimum: float = 0.0) -> Callable[[Any, Any], float]:
    def scorer(a: Any, b: Any) -> float:
        left, right = _text(a), _text(b)
        if not left or not right:
            return 0.0
        score = SequenceMatcher(None, left, right).ratio()
        return score if score >= minimum else 0.0
    return scorer


def _decimal(value: Any) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value).replace(",", "").replace("$", "").strip())
    except InvalidOperation:
        return None


def numeric_tolerance(abs_tol: Any = 0, pct: Any = 0) -> Callable[[Any, Any], float]:
    absolute, percentage = Decimal(str(abs_tol)), Decimal(str(pct))

    def scorer(a: Any, b: Any) -> float:
        left, right = _decimal(a), _decimal(b)
        if left is None or right is None:
            return 0.0
        tolerance = max(abs(left) * percentage, absolute)
        difference = abs(left - right)
        if tolerance == 0:
            return 1.0 if difference == 0 else 0.0
        return max(0.0, 1.0 - float(difference / tolerance))
    return scorer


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


def date_window(days: int) -> Callable[[Any, Any], float]:
    def scorer(a: Any, b: Any) -> float:
        left, right = _date(a), _date(b)
        if left is None or right is None:
            return 0.0
        difference = abs((left - right).days)
        if days <= 0:
            return 1.0 if difference == 0 else 0.0
        return max(0.0, 1.0 - (difference / days))
    return scorer


@dataclass(frozen=True)
class FieldRule:
    """One field to compare.

    ``getter`` is used for both sides. When the two inputs name the field differently, pass
    ``left_getter`` and ``right_getter``. That is the common case across two systems.
    """

    name: str
    getter: Callable[[Any], Any] | None
    scorer: Callable[[Any, Any], float]
    weight: float = 1.0
    required: bool = False
    minimum: float = 0.5
    left_getter: Callable[[Any], Any] | None = None
    right_getter: Callable[[Any], Any] | None = None

    def left_value(self, item: Any) -> Any:
        getter = self.left_getter or self.getter
        return getter(item) if getter else None

    def right_value(self, item: Any) -> Any:
        getter = self.right_getter or self.getter
        return getter(item) if getter else None


@dataclass
class FieldMatch:
    left_id: str
    right_id: str
    score: float
    fields: dict[str, float] = field(default_factory=dict)


@dataclass
class FieldMatchResult:
    matches: list[FieldMatch] = field(default_factory=list)
    unmatched_left: list[str] = field(default_factory=list)
    unmatched_right: list[str] = field(default_factory=list)


class FieldMatcher:
    def __init__(self, fields: Iterable[FieldRule], threshold: float = 0.7,
                 id_getter: Callable[[Any], Any] | None = None,
                 left_id_getter: Callable[[Any], Any] | None = None,
                 right_id_getter: Callable[[Any], Any] | None = None) -> None:
        self.fields = list(fields)
        if not self.fields:
            raise ValueError("at least one field is required")
        self.threshold = threshold
        default = lambda item: item.get("id") if isinstance(item, Mapping) else getattr(item, "id", None)
        self.left_id_getter = left_id_getter or id_getter or default
        self.right_id_getter = right_id_getter or id_getter or default

    def _id(self, item: Any, index: int, getter: Callable[[Any], Any]) -> str:
        value = getter(item)
        return str(value) if value is not None else str(index)

    def _score(self, left: Any, right: Any) -> tuple[float, dict[str, float]] | None:
        scores: dict[str, float] = {}
        total = weight_sum = 0.0
        for rule in self.fields:
            score = max(0.0, min(1.0, float(rule.scorer(rule.left_value(left), rule.right_value(right)))))
            if rule.required and score < rule.minimum:
                return None
            scores[rule.name] = round(score, 4)
            if rule.weight > 0:
                total += score * rule.weight
                weight_sum += rule.weight
        if weight_sum == 0:
            return None
        return total / weight_sum, scores

    def match(self, left: Iterable[Any], right: Iterable[Any]) -> FieldMatchResult:
        left_items = list(left)
        right_items = list(right)
        left_ids = [self._id(item, i, self.left_id_getter) for i, item in enumerate(left_items)]
        right_ids = [self._id(item, i, self.right_id_getter) for i, item in enumerate(right_items)]
        candidates: list[tuple[float, int, int, dict[str, float]]] = []
        for i, a in enumerate(left_items):
            for j, b in enumerate(right_items):
                scored = self._score(a, b)
                if scored and scored[0] >= self.threshold:
                    candidates.append((scored[0], i, j, scored[1]))
        candidates.sort(key=lambda item: (-item[0], item[1], item[2]))
        used_left, used_right, matches = set(), set(), []
        for score, i, j, fields in candidates:
            if i in used_left or j in used_right:
                continue
            used_left.add(i)
            used_right.add(j)
            matches.append(FieldMatch(left_ids[i], right_ids[j], round(score, 4), fields))
        return FieldMatchResult(
            matches,
            [left_ids[i] for i in range(len(left_items)) if i not in used_left],
            [right_ids[j] for j in range(len(right_items)) if j not in used_right],
        )
