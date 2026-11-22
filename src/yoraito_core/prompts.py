"""Versioned prompt templates and a redacted prompt log.

A prompt is code. It should have a name, a version and a hash, the variables it needs should be
explicit, and a log should let you tell which version produced a response without storing secrets.

This module is deliberately small. Product prompts stay in the product; this is the format, the
renderer and the log.
"""

from __future__ import annotations

import hashlib
import json
import string
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

from .redact import redact_text
from .trace import get_trace_id


class PromptError(ValueError):
    pass


class _Strict(dict):
    def __missing__(self, key: str) -> Any:
        raise PromptError(f"missing prompt variable: {key}")


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class PromptTemplate:
    name: str
    body: str
    version: str = "1.0.0"

    @property
    def hash(self) -> str:
        return _hash(self.body)

    def render(self, variables: Mapping[str, Any] | None = None, **kwargs: Any) -> str:
        values = dict(variables or {})
        values.update(kwargs)
        try:
            return string.Formatter().vformat(self.body, (), _Strict(values))
        except PromptError:
            raise
        except (KeyError, IndexError, ValueError) as error:
            raise PromptError(str(error)) from error

    def record(self, rendered: str) -> dict:
        return {
            "name": self.name,
            "version": self.version,
            "prompt_hash": self.hash,
            "rendered_hash": _hash(rendered),
        }


def load_templates(source: str | Path | dict | Iterable[dict]) -> dict[str, PromptTemplate]:
    if isinstance(source, (str, Path)):
        data = json.loads(Path(source).read_text(encoding="utf-8"))
    else:
        data = source
    items: list[dict]
    if isinstance(data, dict):
        items = []
        if "prompts" in data:
            items.extend(data["prompts"])
        for name, value in data.items():
            if name == "prompts":
                continue
            if isinstance(value, str):
                items.append({"name": name, "body": value})
            else:
                items.append({"name": name, **value})
    else:
        items = list(data)
    out = {}
    for item in items:
        template = PromptTemplate(name=item["name"], body=item["body"], version=str(item.get("version", "1.0.0")))
        if template.name in out:
            raise PromptError(f"duplicate prompt: {template.name}")
        out[template.name] = template
    return out


@dataclass
class PromptLog:
    path: str | Path | None = None
    redact: bool = True

    def record(self, template: PromptTemplate, rendered: str, meta: Mapping[str, Any] | None = None) -> dict:
        entry = {
            "at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "trace_id": get_trace_id(),
            **template.record(rendered),
            "rendered": redact_text(rendered) if self.redact else rendered,
            "meta": dict(meta or {}),
        }
        if self.path:
            path = Path(self.path)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, sort_keys=True) + "\n")
        return entry

    def entries(self) -> list[dict]:
        if not self.path or not Path(self.path).exists():
            return []
        return [json.loads(line) for line in Path(self.path).read_text(encoding="utf-8").splitlines() if line.strip()]
