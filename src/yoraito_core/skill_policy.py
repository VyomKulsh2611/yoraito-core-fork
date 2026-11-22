"""Parse a skill's markdown into a structured policy.

The skill format used by the tools is plain markdown with conventional sections: classification
rules, actions, validation rules, an output schema and review points. Parsing it here means a skill
can drive the auditor, a review screen and an agent plan from one file.

This is a port of the policy parser in the paid close, with the product vocabulary removed.
"""

from __future__ import annotations

import json
import re
from typing import Any

_SECTION = re.compile(r"^##\s+(.+?)\s*$", re.MULTILINE)
_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)
_IF_RULE = re.compile(r"^\s*[-*]?\s*If\s+(.+?)\s*(?:→|->|=>)\s*(.+?)\s*$", re.IGNORECASE | re.MULTILINE)
_CONDITION = re.compile(r"^\s*([A-Za-z0-9_.\- ]+?)\s*(>=|<=|!=|=|>|<|in)\s*(.+?)\s*$", re.IGNORECASE)


def _empty() -> dict[str, Any]:
    return {
        "skill_name": "",
        "classification_rules": [],
        "actions": [],
        "validation_rules": [],
        "output_schema": {},
        "review_points": [],
        "instructions": "",
    }


def _sections(markdown: str) -> list[tuple[str, str]]:
    matches = list(_SECTION.finditer(markdown))
    out = []
    for index, match in enumerate(matches):
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(markdown)
        out.append((match.group(1).strip(), markdown[start:end].strip()))
    return out


def _value(text: str) -> Any:
    text = text.strip().strip('"').strip("'")
    lowered = text.lower()
    if lowered in {"true", "false"}:
        return lowered == "true"
    if lowered in {"none", "null"}:
        return None
    if text.startswith("[") and text.endswith("]"):
        return [_value(part) for part in text[1:-1].split(",") if part.strip()]
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        return text


def _condition(text: str) -> dict | None:
    match = _CONDITION.match(text)
    if not match:
        return None
    field_name, operator, raw = match.groups()
    return {"field": field_name.strip(), "operator": operator.lower(), "value": _value(raw)}


def _result(text: str) -> dict:
    match = _CONDITION.match(text)
    if match and match.group(2).lower() == "=":
        return {"field": match.group(1).strip(), "value": _value(match.group(3))}
    return {"value": _value(text)}


def parse_skill_markdown(markdown: str) -> dict[str, Any]:
    if not markdown:
        return _empty()
    policy = _empty()
    policy["instructions"] = markdown

    first = re.search(r"^#\s+(.+)$", markdown, re.MULTILINE)
    if first:
        policy["skill_name"] = re.sub(r"^Skill:\s*", "", first.group(1).strip(), flags=re.IGNORECASE)

    for heading, body in _sections(markdown):
        low = heading.lower()
        if "classification" in low or "rules" in low and "validation" not in low:
            for match in _IF_RULE.finditer(body):
                condition = _condition(match.group(1))
                if condition:
                    policy["classification_rules"].append({
                        "condition": condition,
                        "result": _result(match.group(2)),
                        "text": match.group(0).strip(" -"),
                    })
        elif "validation" in low:
            for line in body.splitlines():
                text = line.strip().lstrip("-*0123456789. ").strip()
                if text:
                    policy["validation_rules"].append({"text": text})
        elif "action" in low:
            for line in body.splitlines():
                text = line.strip().lstrip("-*").strip()
                text = re.sub(r"^\d+[.)]\s*", "", text)
                if text:
                    name, _, detail = text.partition(" - ")
                    policy["actions"].append({"name": name.strip(), "description": detail.strip()})
        elif "review" in low:
            for line in body.splitlines():
                text = line.strip().lstrip("-*0123456789. ").strip()
                if text:
                    policy["review_points"].append({"text": text})
        elif "output" in low and "schema" in low:
            fenced = _FENCE.search(markdown)
            if fenced:
                try:
                    policy["output_schema"] = json.loads(fenced.group(1))
                except json.JSONDecodeError:
                    policy["output_schema"] = {}
    return policy


def to_auditor_rules(policy: dict[str, Any]) -> list[dict]:
    """Turn explicit validation lines into auditor rules where the line names a field and a bound."""
    rules = []
    for item in policy.get("validation_rules", []):
        text = item.get("text", "")
        match = re.search(r"([A-Za-z0-9_.]+)\s+(?:must be|should be)\s+(?:between|within)\s+(-?[\d.]+)\s+and\s+(-?[\d.]+)", text, re.IGNORECASE)
        if match:
            rules.append({"type": "range", "field": match.group(1), "parameters": {"min": float(match.group(2)), "max": float(match.group(3))}, "error_message": text})
            continue
        match = re.search(r"([A-Za-z0-9_.]+)\s+(?:must not be empty|is required|must be present)", text, re.IGNORECASE)
        if match:
            rules.append({"type": "completeness", "field": match.group(1), "error_message": text})
    return rules
