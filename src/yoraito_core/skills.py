"""Skill manifests and selection.

A skill is a documented method: what it does, when to use it, the inputs it needs, and the phrases
that should route to it. The tools, the agent runner and the website all need the same thing: given
a request and the available inputs, pick the right skill and explain why.

This is the shared implementation. It is keyword and input-fit based on purpose: no model call, no
embedding service, so a routing decision is reproducible and testable. An embedding scorer can be
added later behind the same interface.

The two rules that matter:

- **Explain the decision.** Every score carries reasons, and a close call is marked ambiguous rather
  than silently choosing.
- **Confusable skills are declared.** A skill can name the skills it is often confused with; when two
  are close, the selector says so.

Manifest shape (JSON)::

    {
      "id": "bank-rec-tie-out",
      "name": "Bank Rec Tie-Out",
      "description": "Match a bank statement to the ledger and prove the tie-out.",
      "triggers": ["bank reconciliation", "tie out bank"],
      "tags": ["reconciliation", "bank"],
      "boost_keywords": ["statement", "cleared"],
      "example_phrases": ["Match my bank statement to QuickBooks"],
      "confusable_with": ["recon-exceptions"],
      "inputs": [{"name": "bank statement", "role": "bank", "required": true}],
      "outputs": ["match groups", "exceptions"],
      "active": true
    }
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Iterable

_STOP = frozenset("a an and are as at be by for from how i in is it my of on or the to what when with you your".split())
_WORD = re.compile(r"[a-z0-9]+")


def tokens(text: str) -> set[str]:
    words = set(_WORD.findall((text or "").lower()))
    words = {w for w in words if w not in _STOP and len(w) > 1}
    return {w[:-1] if len(w) > 3 and w.endswith("s") else w for w in words}


def similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, (a or "").lower(), (b or "").lower()).ratio()


@dataclass(frozen=True)
class SkillInput:
    name: str
    role: str | None = None
    required: bool = True
    columns: tuple[str, ...] = ()

    @classmethod
    def from_any(cls, value) -> "SkillInput":
        if isinstance(value, str):
            return cls(name=value)
        return cls(
            name=str(value.get("name") or ""),
            role=value.get("role"),
            required=bool(value.get("required", True)),
            columns=tuple(value.get("columns") or ()),
        )

    def matches(self, provided: set[str]) -> bool:
        candidates = {self.name, self.role or ""}
        candidates.update(self.columns)
        return bool(provided & {t for c in candidates for t in tokens(c)})


@dataclass
class SkillManifest:
    id: str
    name: str
    description: str = ""
    version: str = "1.0.0"
    tags: tuple[str, ...] = ()
    triggers: tuple[str, ...] = ()
    boost_keywords: tuple[str, ...] = ()
    example_phrases: tuple[str, ...] = ()
    confusable_with: tuple[str, ...] = ()
    inputs: tuple[SkillInput, ...] = ()
    outputs: tuple[str, ...] = ()
    active: bool = True
    source: str = ""
    licence: str = ""

    @classmethod
    def from_dict(cls, data: dict) -> "SkillManifest":
        skill_id = str(data.get("id") or data.get("slug") or "").strip()
        name = str(data.get("name") or data.get("title") or skill_id).strip()
        if not skill_id:
            raise ValueError("skill has no id")
        return cls(
            id=skill_id,
            name=name,
            description=str(data.get("description") or "").strip(),
            version=str(data.get("version") or "1.0.0"),
            tags=tuple(data.get("tags") or ()),
            triggers=tuple(data.get("triggers") or ()),
            boost_keywords=tuple(data.get("boost_keywords") or ()),
            example_phrases=tuple(data.get("example_phrases") or ()),
            confusable_with=tuple(data.get("confusable_with") or ()),
            inputs=tuple(SkillInput.from_any(v) for v in (data.get("inputs") or ())),
            outputs=tuple(data.get("outputs") or ()),
            active=bool(data.get("active", True)),
            source=str(data.get("source") or ""),
            licence=str(data.get("licence") or ""),
        )

    def selector_text(self) -> str:
        return " ".join([self.name, self.description, *self.tags, *self.triggers, *self.example_phrases])


@dataclass
class SkillDecision:
    skill: SkillManifest | None
    score: float
    reasons: list[str] = field(default_factory=list)
    alternatives: list[tuple[SkillManifest, float]] = field(default_factory=list)
    ambiguous: bool = False
    task: str = ""

    def require(self) -> SkillManifest:
        if self.skill is None:
            raise LookupError(f"no skill matched: {self.task!r}")
        return self.skill


def load_skills(source: str | Path | dict | Iterable[dict]) -> list[SkillManifest]:
    """Load manifests from a path, a list, a single dict, or ``{"skills": [...]}``."""
    if isinstance(source, (str, Path)):
        data = json.loads(Path(source).read_text(encoding="utf-8"))
    else:
        data = source
    if isinstance(data, dict):
        data = data.get("skills", data)
    if isinstance(data, dict):
        data = [data]
    manifests = [SkillManifest.from_dict(item) for item in data]
    return manifests


class SkillIndex:
    def __init__(self, manifests: Iterable[SkillManifest]) -> None:
        self.skills = list(manifests)
        self.by_id = {skill.id: skill for skill in self.skills}

    @classmethod
    def from_source(cls, source) -> "SkillIndex":
        return cls(load_skills(source))

    def select(self, task: str, inputs: dict | Iterable[str] | None = None,
               limit: int = 3, include_inactive: bool = False) -> SkillDecision:
        provided: set[str] = set()
        if isinstance(inputs, dict):
            for key, value in inputs.items():
                provided |= tokens(str(key))
                if isinstance(value, str):
                    provided |= tokens(value)
        elif inputs:
            provided = set().union(*(tokens(str(x)) for x in inputs))

        scored: list[tuple[SkillManifest, float, list[str]]] = []
        for skill in self.skills:
            if not skill.active and not include_inactive:
                continue
            score, reasons = self._score(skill, task, provided)
            scored.append((skill, score, reasons))
        scored.sort(key=lambda item: (-item[1], item[0].id))

        if not scored or scored[0][1] <= 0:
            return SkillDecision(None, 0.0, ["no positive match"], task=task)

        best, best_score, best_reasons = scored[0]
        alternatives = [(skill, score) for skill, score, _ in scored[1:limit]]
        ambiguous = False
        if alternatives:
            second, second_score = alternatives[0]
            related = second.id in best.confusable_with or best.id in second.confusable_with
            if related and best_score - second_score < 3.0:
                ambiguous = True
                best_reasons = best_reasons + [f"close call with {second.id} ({second_score:.1f})"]
        return SkillDecision(best, best_score, best_reasons, alternatives, ambiguous, task)

    def select_best(self, task: str, inputs=None) -> SkillManifest | None:
        return self.select(task, inputs).skill

    def _score(self, skill: SkillManifest, task: str, provided: set[str]) -> tuple[float, list[str]]:
        score = 0.0
        reasons: list[str] = []
        text = (task or "").lower()
        task_tokens = tokens(task)

        for trigger in skill.triggers:
            if trigger and trigger.lower() in text:
                score += 6.0
                reasons.append(f"trigger:{trigger}")

        for keyword in skill.boost_keywords:
            if keyword.lower() in task_tokens:
                score += 3.0
                reasons.append(f"keyword:{keyword}")

        for tag in skill.tags:
            if tag.lower() in task_tokens:
                score += 2.0
                reasons.append(f"tag:{tag}")

        if skill.example_phrases:
            best = max(similarity(task, phrase) for phrase in skill.example_phrases)
            if best > 0.45:
                score += 4.0 * best
                reasons.append(f"example similarity:{best:.2f}")

        overlap = task_tokens & tokens(skill.name + " " + skill.description)
        if overlap:
            score += min(4.0, 0.5 * len(overlap))
            reasons.append("description overlap:" + ",".join(sorted(overlap)))

        if provided:
            for declared in skill.inputs:
                if declared.matches(provided):
                    score += 2.0
                    reasons.append(f"input:{declared.name}")
                elif declared.required:
                    score -= 3.0
                    reasons.append(f"missing input:{declared.name}")
        return score, reasons
