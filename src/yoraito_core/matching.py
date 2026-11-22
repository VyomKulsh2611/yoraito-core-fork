"""Deterministic matching for reconciliation.

One record is matched to one or more records in another set, in passes, with a reason for every
match. The engine is deliberately boring: it does not guess, it does not use a model, and a
reviewer can explain any match from its kind and its inputs.

Passes, in order:

1. ``exact``       same amount, same date, same reference or description.
2. ``amount_date`` same amount, date within the window.
3. ``fuzzy``       same amount, date within the window, description similarity over the threshold.
4. ``split``       one record against two to ``max_split`` records that sum to it.

The output keeps every unmatched id, so an exception workflow has something to work with. This is
the primitive behind yoraito-recon and the due diligence reconciliation, and it is the one the
paid close uses too.
"""

from __future__ import annotations

import itertools
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher
from typing import Iterable

_NON_WORD = re.compile(r"[^a-z0-9 ]+")


def parse_amount(value: object) -> Decimal:
    if isinstance(value, Decimal):
        return value
    if isinstance(value, (int, float)):
        return Decimal(str(value))
    text = str(value or "").strip().replace(",", "").replace("$", "").replace(" ", "")
    if text.startswith("(") and text.endswith(")"):
        text = "-" + text[1:-1]
    try:
        return Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"not an amount: {value!r}") from exc


def normalise(text: str) -> str:
    return " ".join(_NON_WORD.sub(" ", (text or "").lower()).split())


def similarity(a: str, b: str) -> float:
    a, b = normalise(a), normalise(b)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return SequenceMatcher(None, a, b).ratio()


@dataclass(frozen=True)
class Record:
    id: str
    amount: Decimal
    date: date | None = None
    description: str = ""
    reference: str = ""


@dataclass(frozen=True)
class Rule:
    tolerance: Decimal = Decimal("0.01")
    date_window_days: int = 3
    fuzzy_threshold: float = 0.86
    allow_split: bool = True
    max_split: int = 4
    amount_tolerance_pct: Decimal = Decimal("0")
    date_variance_days: int = 10
    composite_amount_pct: Decimal = Decimal("0")
    composite_date_days: int = 30
    composite_threshold: float = 0.6


@dataclass
class Match:
    left: tuple[str, ...]
    right: tuple[str, ...]
    kind: str
    score: float
    reason: str


@dataclass
class Result:
    matches: list[Match] = field(default_factory=list)
    unmatched_left: list[str] = field(default_factory=list)
    unmatched_right: list[str] = field(default_factory=list)

    @property
    def summary(self) -> dict:
        by_kind: dict[str, int] = {}
        for match in self.matches:
            by_kind[match.kind] = by_kind.get(match.kind, 0) + 1
        return {
            "matched": len(self.matches),
            "unmatched_left": len(self.unmatched_left),
            "unmatched_right": len(self.unmatched_right),
            "by_kind": by_kind,
        }


class Matcher:
    def __init__(self, rule: Rule | None = None, max_split_attempts: int = 50_000) -> None:
        self.rule = rule or Rule()
        self.max_split_attempts = max_split_attempts

    # -- helpers ---------------------------------------------------------------------------------

    def _amount_close(self, a: Decimal, b: Decimal) -> bool:
        return abs(a - b) <= self.rule.tolerance

    def _pct_tolerance(self, a: Decimal, pct: Decimal) -> Decimal:
        return max(abs(a) * pct, self.rule.tolerance)

    def _days(self, a: date | None, b: date | None) -> int | None:
        if a is None and b is None:
            return 0
        if a is None or b is None:
            return None
        return abs((a - b).days)

    def _within_window(self, a: date | None, b: date | None) -> bool:
        days = self._days(a, b)
        return days is not None and days <= self.rule.date_window_days

    @staticmethod
    def _same_sign(a: Decimal, b: Decimal) -> bool:
        return (a >= 0) == (b >= 0)

    def _consume(self, candidates: list[tuple[float, Match]], used_left: set[str],
                 used_right: set[str], out: list[Match]) -> None:
        for score, match in candidates:
            if any(i in used_left for i in match.left) or any(i in used_right for i in match.right):
                continue
            used_left.update(match.left)
            used_right.update(match.right)
            out.append(match)

    # -- passes ----------------------------------------------------------------------------------

    def _exact(self, left: list[Record], right: list[Record]) -> list[tuple[float, Match]]:
        candidates = []
        for a in left:
            for b in right:
                if not self._same_sign(a.amount, b.amount) or not self._amount_close(a.amount, b.amount):
                    continue
                if (a.date is None) != (b.date is None) or a.date != b.date:
                    continue
                ref = normalise(a.reference) and normalise(a.reference) == normalise(b.reference)
                desc = normalise(a.description) and normalise(a.description) == normalise(b.description)
                if not (ref or desc):
                    continue
                why = "same amount, same date, same reference" if ref else "same amount, same date, same description"
                candidates.append((1.0, Match((a.id,), (b.id,), "exact", 1.0, why)))
        return candidates

    def _amount_date(self, left: list[Record], right: list[Record]) -> list[tuple[float, Match]]:
        candidates = []
        for a in left:
            for b in right:
                if not self._same_sign(a.amount, b.amount) or not self._amount_close(a.amount, b.amount):
                    continue
                days = self._days(a.date, b.date)
                if days is None or days > self.rule.date_window_days:
                    continue
                score = round(0.95 - min(days, 30) * 0.01, 4)
                candidates.append((score, Match((a.id,), (b.id,), "amount_date", score,
                                                f"same amount, {days} day(s) apart")))
        return candidates

    def _fuzzy(self, left: list[Record], right: list[Record]) -> list[tuple[float, Match]]:
        candidates = []
        for a in left:
            for b in right:
                if not self._same_sign(a.amount, b.amount) or not self._amount_close(a.amount, b.amount):
                    continue
                if not self._within_window(a.date, b.date):
                    continue
                score = similarity(a.description, b.description)
                if score < self.rule.fuzzy_threshold:
                    continue
                candidates.append((round(0.8 + 0.15 * score, 4),
                                   Match((a.id,), (b.id,), "fuzzy", round(score, 4),
                                         f"same amount, description {score:.0%} similar")))
        return candidates

    def _date_variance(self, left: list[Record], right: list[Record]) -> list[tuple[float, Match]]:
        """Same amount within a percentage tolerance, a wider date window, a lower score."""
        candidates = []
        pct = self.rule.amount_tolerance_pct
        if pct <= 0 or self.rule.date_variance_days <= self.rule.date_window_days:
            return candidates
        for a in left:
            tolerance = self._pct_tolerance(a.amount, pct)
            for b in right:
                if not self._same_sign(a.amount, b.amount):
                    continue
                difference = abs(a.amount - b.amount)
                if difference > tolerance:
                    continue
                days = self._days(a.date, b.date)
                if days is None or days <= self.rule.date_window_days or days > self.rule.date_variance_days:
                    continue
                date_score = 1.0 - (days / self.rule.date_variance_days)
                amount_score = 1.0 - (float(difference) / float(tolerance)) if tolerance else 1.0
                score = round(0.6 * date_score + 0.4 * amount_score, 4)
                if score >= 0.5:
                    candidates.append((score, Match(
                        (a.id,), (b.id,), "date_variance", score,
                        f"amount within {pct:.0%}, {days} day(s) apart")))
        return candidates

    def _composite(self, left: list[Record], right: list[Record]) -> list[tuple[float, Match]]:
        """Weighted amount, date and description score, with at least two fields passing."""
        candidates = []
        pct = self.rule.composite_amount_pct
        if pct <= 0:
            return candidates
        for a in left:
            tolerance = self._pct_tolerance(a.amount, pct)
            for b in right:
                if not self._same_sign(a.amount, b.amount):
                    continue
                difference = abs(a.amount - b.amount)
                amount_score = max(0.0, 1.0 - (float(difference) / float(tolerance))) if tolerance else 0.0
                days = self._days(a.date, b.date)
                date_score = max(0.0, 1.0 - (days / self.rule.composite_date_days)) if days is not None else 0.0
                description_score = similarity(a.description, b.description)
                composite = (0.5 * amount_score) + (0.3 * date_score) + (0.2 * description_score)
                passing = sum((amount_score >= 0.7, date_score >= 0.5, description_score >= 0.6))
                if composite >= self.rule.composite_threshold and passing >= 2:
                    candidates.append((round(composite, 4), Match(
                        (a.id,), (b.id,), "composite", round(composite, 4),
                        f"amount {amount_score:.0%}, date {date_score:.0%}, description {description_score:.0%}")))
        return candidates

    def _split(self, left: list[Record], right: list[Record]) -> list[tuple[float, Match]]:
        if not self.rule.allow_split:
            return []
        candidates: list[tuple[float, Match]] = []
        attempts = 0

        def add(one: Record, many: list[Record], orientation: str) -> None:
            nonlocal attempts
            total = sum((r.amount for r in many), Decimal("0"))
            if not self._amount_close(total, one.amount):
                return
            if not all(self._same_sign(r.amount, one.amount) for r in many):
                return
            if not all(self._within_window(one.date, r.date) for r in many):
                return
            if orientation == "left_one":
                match = Match((one.id,), tuple(r.id for r in many), "split", 0.85,
                              f"one record equals {len(many)} records that sum to it")
            else:
                match = Match(tuple(r.id for r in many), (one.id,), "split", 0.85,
                              f"{len(many)} records sum to one opposite record")
            candidates.append((0.85, match))

        for a in left:
            for size in range(2, min(self.rule.max_split, len(right)) + 1):
                for group in itertools.combinations(right, size):
                    attempts += 1
                    if attempts > self.max_split_attempts:
                        return candidates
                    add(a, list(group), "left_one")

        for b in right:
            for size in range(2, min(self.rule.max_split, len(left)) + 1):
                for group in itertools.combinations(left, size):
                    attempts += 1
                    if attempts > self.max_split_attempts:
                        return candidates
                    add(b, list(group), "right_one")

        return candidates

    # -- entry point -----------------------------------------------------------------------------

    def match(self, left: Iterable[Record], right: Iterable[Record]) -> Result:
        left = list(left)
        right = list(right)
        used_left: set[str] = set()
        used_right: set[str] = set()
        matches: list[Match] = []

        for build in (self._exact, self._amount_date, self._fuzzy, self._date_variance, self._composite):
            candidates = [(score, m) for score, m in build(left, right)
                          if not any(i in used_left for i in m.left)
                          and not any(i in used_right for i in m.right)]
            candidates.sort(key=lambda item: (-item[0], item[1].left, item[1].right))
            self._consume(candidates, used_left, used_right, matches)

        remaining_left = [r for r in left if r.id not in used_left]
        remaining_right = [r for r in right if r.id not in used_right]
        split = self._split(remaining_left, remaining_right)
        split.sort(key=lambda item: (-item[0], item[1].left, item[1].right))
        self._consume(split, used_left, used_right, matches)

        return Result(
            matches=matches,
            unmatched_left=[r.id for r in left if r.id not in used_left],
            unmatched_right=[r.id for r in right if r.id not in used_right],
        )
