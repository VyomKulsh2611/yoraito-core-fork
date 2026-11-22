"""Evidence packs: a hash-chained record plus a verifiable ZIP.

The idea is simple and it is the one the product is built on: a reviewer should be able to take
a pack, open it offline, and confirm that nothing in it changed after it was produced.

A pack contains:

- ``manifest.json``: the tool and version, the files with their SHA-256 and size, an append-only
  hash chain of events (files added, records written, approvals), and an optional HMAC signature.
- ``files/``: the source files and outputs, byte for byte.
- ``verify.py``: a standalone verifier that needs only the Python standard library. An auditor can
  run ``python verify.py pack.zip`` with no Yoraito code installed.
- ``README.txt``: what the pack is and how to check it.

Nothing here knows about accounting. It is the same primitive for a reconciliation, a model diff,
a due diligence deliverable or a close package.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

SCHEMA = "yoraito.evidence/v1"
GENESIS = "0" * 64


def now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def canonical(value: Any) -> bytes:
    """Stable JSON for hashing: sorted keys, no whitespace, decimals and dates as strings."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | Path, chunk: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for block in iter(lambda: fh.read(chunk), b""):
            digest.update(block)
    return digest.hexdigest()


class HashChain:
    """An append-only list where each entry carries the hash of the one before it."""

    def __init__(self, entries: Iterable[dict] | None = None) -> None:
        self.entries: list[dict] = list(entries or [])

    def append(self, kind: str, subject: str, payload: dict | None = None, recorded_at: str | None = None) -> dict:
        previous = self.entries[-1]["hash"] if self.entries else GENESIS
        entry = {
            "seq": len(self.entries),
            "recorded_at": recorded_at or now(),
            "kind": kind,
            "subject": subject,
            "payload": payload or {},
            "previous": previous,
        }
        entry["hash"] = sha256_bytes(canonical(entry))
        self.entries.append(entry)
        return entry

    def verify(self) -> tuple[bool, str]:
        previous = GENESIS
        for index, entry in enumerate(self.entries):
            if entry.get("seq") != index:
                return False, f"entry {index}: sequence is {entry.get('seq')!r}"
            if entry.get("previous") != previous:
                return False, f"entry {index}: previous hash does not match"
            body = {k: v for k, v in entry.items() if k != "hash"}
            if entry.get("hash") != sha256_bytes(canonical(body)):
                return False, f"entry {index}: hash does not match its content"
            previous = entry["hash"]
        return True, ""


class Manifest:
    """The JSON at the centre of a pack. Add files and records, then sign and write."""

    def __init__(self, tool: str, version: str = "", meta: dict | None = None,
                 created_at: str | None = None) -> None:
        self.tool = tool
        self.version = version
        self.created_at = created_at or now()
        self.meta = meta or {}
        self.files: dict[str, dict] = {}
        self.links: list[dict] = []
        self.chain = HashChain()

    def add_file(self, archive_name: str, path: str | Path) -> dict:
        content = Path(path).read_bytes()
        return self.add_bytes(archive_name, content, source=str(path))

    def add_bytes(self, archive_name: str, content: bytes, source: str = "") -> dict:
        record = {"sha256": sha256_bytes(content), "bytes": len(content)}
        if source:
            record["source"] = source
        self.files[archive_name] = record
        return self.chain.append("file.added", archive_name, record)

    def record(self, kind: str, subject: str, payload: dict | None = None) -> dict:
        return self.chain.append(kind, subject, payload)

    def link(self, from_ref: str, to_ref: str, relation: str, meta: dict | None = None) -> dict:
        """Record that one thing supports another: a record to a file, a task to a record."""
        entry = {"from": str(from_ref), "to": str(to_ref), "relation": str(relation)}
        if meta:
            entry["meta"] = dict(meta)
        self.links.append(entry)
        self.chain.append("link.added", f"{from_ref}->{to_ref}", entry)
        return entry

    def to_dict(self) -> dict:
        return {
            "schema": SCHEMA,
            "tool": self.tool,
            "version": self.version,
            "created_at": self.created_at,
            "meta": self.meta,
            "files": self.files,
            "links": self.links,
            "chain": self.chain.entries,
        }

    def digest(self) -> str:
        return sha256_bytes(canonical(self.to_dict()))

    def sign(self, key: bytes) -> str:
        return hmac.new(key, self.digest().encode("ascii"), hashlib.sha256).hexdigest()


VERIFIER = '''#!/usr/bin/env python3
"""Offline verifier for a Yoraito evidence pack. Standard library only.

    python verify.py pack.zip
    YORAITO_EVIDENCE_KEY=<hex key> python verify.py pack.zip

Exit code 0 means every file, the hash chain and, if a key was supplied, the signature match.
"""
import hashlib, hmac, json, os, sys, zipfile

GENESIS = "0" * 64

def canonical(v):
    return json.dumps(v, sort_keys=True, separators=(",", ":"), default=str).encode()

def main():
    if len(sys.argv) != 2:
        print("usage: python verify.py <pack.zip>"); return 2
    path = sys.argv[1]
    with zipfile.ZipFile(path) as z:
        manifest = json.loads(z.read("manifest.json"))
        errors = []
        for name, meta in manifest.get("files", {}).items():
            try:
                data = z.read("files/" + name)
            except KeyError:
                errors.append("missing file: " + name); continue
            if hashlib.sha256(data).hexdigest() != meta.get("sha256"):
                errors.append("hash mismatch: " + name)
            if len(data) != meta.get("bytes"):
                errors.append("size mismatch: " + name)
        prev = GENESIS
        for i, e in enumerate(manifest.get("chain", [])):
            if e.get("previous") != prev:
                errors.append("chain broken at entry %d" % i); break
            body = {k: v for k, v in e.items() if k != "hash"}
            if hashlib.sha256(canonical(body)).hexdigest() != e.get("hash"):
                errors.append("chain hash mismatch at entry %d" % i); break
            prev = e["hash"]
        sig = manifest.get("signature")
        key = os.environ.get("YORAITO_EVIDENCE_KEY")
        if sig and not key:
            print("note: pack is signed; set YORAITO_EVIDENCE_KEY to check the signature")
        if sig and key:
            body = {k: v for k, v in manifest.items() if k != "signature"}
            expected = hmac.new(bytes.fromhex(key), hashlib.sha256(canonical(body)).hexdigest().encode(), hashlib.sha256).hexdigest()
            if not hmac.compare_digest(expected, sig.get("value", "")):
                errors.append("signature mismatch")
    if errors:
        print("FAILED")
        for e in errors: print("  " + e)
        return 1
    print("OK: %d file(s), %d chain entry/entries" % (len(manifest.get("files", {})), len(manifest.get("chain", []))))
    return 0

if __name__ == "__main__":
    sys.exit(main())
'''

README = """Yoraito evidence pack
=====================

This pack was produced by {tool} {version} at {created_at}.

To check it, with no Yoraito software installed:

    python verify.py this-file.zip

The verifier checks that every file matches its SHA-256 in manifest.json and that the hash
chain has not been edited. If the pack is signed, set YORAITO_EVIDENCE_KEY to the key you
were given and run it again to check the signature.

manifest.json is the record. files/ holds the evidence. Nothing was changed after the pack
was written, or the check above will fail.
"""


class EvidencePack:
    def __init__(self, tool: str, version: str = "", meta: dict | None = None) -> None:
        self.manifest = Manifest(tool=tool, version=version, meta=meta)
        self._files: dict[str, bytes] = {}

    def add_file(self, path: str | Path, archive_name: str | None = None) -> dict:
        path = Path(path)
        return self.add_bytes(archive_name or path.name, path.read_bytes(), source=str(path))

    def add_bytes(self, archive_name: str, content: bytes, source: str = "") -> dict:
        self._files[archive_name] = content
        return self.manifest.add_bytes(archive_name, content, source=source)

    def record(self, kind: str, subject: str, payload: dict | None = None) -> dict:
        return self.manifest.record(kind, subject, payload)

    def link(self, from_ref: str, to_ref: str, relation: str, meta: dict | None = None) -> dict:
        return self.manifest.link(from_ref, to_ref, relation, meta=meta)

    def write(self, output: str | Path, key: bytes | None = None) -> Path:
        output = Path(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        manifest = self.manifest.to_dict()
        if key:
            manifest["signature"] = {"alg": "HMAC-SHA256", "value": self.manifest.sign(key)}
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr("manifest.json", json.dumps(manifest, indent=2, sort_keys=True))
            for name, content in self._files.items():
                z.writestr("files/" + name, content)
            z.writestr("verify.py", VERIFIER)
            z.writestr("README.txt", README.format(
                tool=self.manifest.tool, version=self.manifest.version or "(unversioned)",
                created_at=self.manifest.created_at))
        return output

    @staticmethod
    def verify(path: str | Path, key: bytes | None = None) -> dict:
        errors: list[str] = []
        with zipfile.ZipFile(path) as z:
            try:
                manifest = json.loads(z.read("manifest.json"))
            except KeyError:
                return {"ok": False, "errors": ["manifest.json is missing"]}
            if manifest.get("schema") != SCHEMA:
                errors.append(f"unknown schema: {manifest.get('schema')!r}")
            for name, meta in manifest.get("files", {}).items():
                try:
                    content = z.read("files/" + name)
                except KeyError:
                    errors.append(f"missing file: {name}")
                    continue
                if sha256_bytes(content) != meta.get("sha256"):
                    errors.append(f"hash mismatch: {name}")
                if len(content) != meta.get("bytes"):
                    errors.append(f"size mismatch: {name}")
            chain = HashChain(manifest.get("chain", []))
            ok, why = chain.verify()
            if not ok:
                errors.append("chain: " + why)
            signature = manifest.get("signature")
            if signature and key:
                body = {k: v for k, v in manifest.items() if k != "signature"}
                expected = hmac.new(key, sha256_bytes(canonical(body)).encode("ascii"), hashlib.sha256).hexdigest()
                if not hmac.compare_digest(expected, signature.get("value", "")):
                    errors.append("signature mismatch")
            elif signature and not key:
                errors.append("pack is signed; supply the key to check it")
        return {
            "ok": not errors,
            "files": len(manifest.get("files", {})),
            "chain": len(manifest.get("chain", [])),
            "signed": bool(manifest.get("signature")),
            "errors": errors,
        }
