"""A close package: sections, their evidence, and an archive check.

A close package is not just a ZIP of files. It has a period, an entity, named sections (trial balance,
bank reconciliations, sign-offs), a file or record behind every section, and links that say which
record supports which file. This module builds that on top of :mod:`yoraito_core.evidence` and
validates it before it is issued.
"""

from __future__ import annotations

import json
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from .evidence import EvidencePack


@dataclass
class CloseSection:
    name: str
    files: list[str] = field(default_factory=list)
    records: list[str] = field(default_factory=list)


class ClosePackage:
    def __init__(self, tool: str, period: str, entity: str | None = None,
                 version: str = "", meta: dict | None = None) -> None:
        self.tool = tool
        self.period = period
        self.entity = entity
        self.version = version
        self.meta = dict(meta or {})
        self.sections: dict[str, CloseSection] = {}
        self._pack = EvidencePack(tool=tool, version=version, meta={
            **self.meta, "period": period, "entity": entity})

    def section(self, name: str) -> CloseSection:
        if name not in self.sections:
            self.sections[name] = CloseSection(name)
        return self.sections[name]

    def add_file(self, path: str | Path, section: str, archive_name: str | None = None) -> str:
        path = Path(path)
        name = archive_name or path.name
        self._pack.add_file(path, archive_name=name)
        self.section(section).files.append(name)
        self._pack.link(f"section:{section}", name, "contains")
        return name

    def add_record(self, section: str, ref: str, payload: dict | None = None) -> None:
        self.section(section).records.append(ref)
        self._pack.record("record", f"{section}:{ref}", payload)
        self._pack.link(f"section:{section}", f"{section}:{ref}", "contains")

    def link(self, from_ref: str, to_ref: str, relation: str, meta: dict | None = None) -> dict:
        return self._pack.link(from_ref, to_ref, relation, meta=meta)

    def build(self) -> EvidencePack:
        self._pack.manifest.meta.update({
            "period": self.period,
            "entity": self.entity,
            "sections": [
                {"name": section.name, "files": section.files, "records": section.records}
                for section in self.sections.values()
            ],
        })
        return self._pack

    def write(self, path: str | Path, key: bytes | None = None) -> Path:
        return self.build().write(path, key=key)


def validate_close_package(path: str | Path, key: bytes | None = None,
                           required_sections: list[str] | None = None,
                           require_signed: bool = False) -> dict:
    """Verify the pack, then check the archive rules."""
    report = EvidencePack.verify(path, key=key)
    errors = list(report.get("errors", []))
    period = entity = None
    sections: list[str] = []
    with zipfile.ZipFile(path) as archive:
        try:
            manifest = json.loads(archive.read("manifest.json"))
        except (KeyError, json.JSONDecodeError):
            manifest = {}
    meta = manifest.get("meta", {}) or {}
    period, entity = meta.get("period"), meta.get("entity")
    entries = meta.get("sections", []) or []
    sections = [entry.get("name") for entry in entries if isinstance(entry, dict)]
    if not period:
        errors.append("the package has no period")
    for required in required_sections or []:
        if required not in sections:
            errors.append(f"missing section: {required}")
    for entry in entries:
        if not entry.get("files") and not entry.get("records"):
            errors.append(f"empty section: {entry.get('name')}")
    if require_signed and not manifest.get("signature"):
        errors.append("the package is not signed")
    return {"ok": not errors, "errors": errors, "period": period, "entity": entity,
            "sections": sections, "verified": report.get("ok", False)}
