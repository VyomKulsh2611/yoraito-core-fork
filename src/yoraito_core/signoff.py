"""An append-only sign-off ledger with stage fingerprints and separation of duties.

A stage is signed off against a *state*. Store a fingerprint of that state with the decision, and
a later change upstream makes the sign-off visibly stale instead of silently wrong.

The ledger records who decided what. It never computes a number. That is the same rule the AI
boundary uses, applied to people.

Two controls are built in because every product needed them:

- **Separation of duties.** The person who prepared a stage cannot approve it.
- **Role floor.** Approvals need at least the configured role rank.

Every row is hash-chained, and can be HMAC-signed, so editing the history is detectable.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

DEFAULT_ROLE_RANK = {"viewer": 10, "analyst": 20, "reviewer": 30, "manager": 40, "owner": 50}
# Kept for callers that imported it. New code passes ``role_ranks`` to the ledger.
ROLE_RANK = DEFAULT_ROLE_RANK
ACTIONS = {"submitted", "approved", "rejected", "edited", "reopened", "delegated"}
GENESIS = "0" * 64


def now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")


def fingerprint(stage: str, state: Any) -> str:
    return hashlib.sha256(canonical({"stage": stage, "state": state})).hexdigest()


class SeparationOfDutiesError(ValueError):
    """The preparer tried to approve their own work."""


class RoleError(ValueError):
    """The actor's role is below the approval floor."""


class SignoffLedger:
    def __init__(self, path: str | Path, key: bytes | None = None,
                 min_approval_role: str = "reviewer",
                 role_ranks: dict[str, int] | None = None,
                 override_role: str = "manager",
                 stage_roles: dict[str, str] | None = None,
                 required_approvals: int | dict[str, int] = 1) -> None:
        self.role_ranks = dict(role_ranks or DEFAULT_ROLE_RANK)
        if min_approval_role not in self.role_ranks:
            raise ValueError(f"unknown role: {min_approval_role}")
        if override_role not in self.role_ranks:
            raise ValueError(f"unknown role: {override_role}")
        self.path = str(path)
        self.key = key
        self.min_approval_role = min_approval_role
        self.override_role = override_role
        self.stage_roles = dict(stage_roles or {})
        for stage, role in self.stage_roles.items():
            if role not in self.role_ranks:
                raise ValueError(f"unknown role for stage {stage!r}: {role!r}")
        self.required_approvals = required_approvals
        self._db = sqlite3.connect(self.path)
        self._db.row_factory = sqlite3.Row
        self._db.execute(
            """
            CREATE TABLE IF NOT EXISTS decisions (
              seq          INTEGER PRIMARY KEY,
              id           TEXT NOT NULL UNIQUE,
              stage        TEXT NOT NULL,
              subject      TEXT,
              action       TEXT NOT NULL,
              actor        TEXT NOT NULL,
              role         TEXT NOT NULL,
              preparer     TEXT,
              comment      TEXT,
              fingerprint  TEXT NOT NULL,
              previous     TEXT NOT NULL,
              hash         TEXT NOT NULL,
              signature    TEXT,
              created_at   TEXT NOT NULL
            )
            """
        )
        self._db.commit()

    def close(self) -> None:
        self._db.close()

    def __enter__(self) -> "SignoffLedger":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _rows(self, stage: str | None = None) -> list[sqlite3.Row]:
        if stage:
            return list(self._db.execute("SELECT * FROM decisions WHERE stage=? ORDER BY seq", (stage,)))
        return list(self._db.execute("SELECT * FROM decisions ORDER BY seq"))

    def _append(self, stage: str, action: str, actor: str, role: str, state: Any,
                subject: str | None = None, preparer: str | None = None,
                comment: str = "") -> dict:
        if action not in ACTIONS:
            raise ValueError(f"unknown action: {action}")
        rows = self._rows()
        seq = len(rows)
        previous = rows[-1]["hash"] if rows else GENESIS
        row = {
            "seq": seq,
            "id": str(uuid.uuid4()),
            "stage": stage,
            "subject": subject,
            "action": action,
            "actor": actor,
            "role": role,
            "preparer": preparer,
            "comment": comment,
            "fingerprint": fingerprint(stage, state),
            "previous": previous,
            "created_at": now(),
        }
        row["hash"] = hashlib.sha256(canonical(row)).hexdigest()
        row["signature"] = (
            hmac.new(self.key, row["hash"].encode("ascii"), hashlib.sha256).hexdigest()
            if self.key else None
        )
        self._db.execute(
            """INSERT INTO decisions
               (seq,id,stage,subject,action,actor,role,preparer,comment,fingerprint,previous,hash,signature,created_at)
               VALUES (:seq,:id,:stage,:subject,:action,:actor,:role,:preparer,:comment,:fingerprint,:previous,:hash,:signature,:created_at)""",
            row,
        )
        self._db.commit()
        return row

    def submit(self, stage: str, state: Any, actor: str, role: str = "owner",
               subject: str | None = None, comment: str = "") -> dict:
        return self._append(stage, "submitted", actor, role, state, subject=subject, comment=comment)

    def decide(self, stage: str, state: Any, action: str, actor: str, role: str,
               subject: str | None = None, preparer: str | None = None,
               comment: str = "") -> dict:
        if action == "approved":
            floor = self.stage_roles.get(stage, self.min_approval_role)
            if self.role_ranks.get(role, 0) < self.role_ranks[floor]:
                raise RoleError(f"{role!r} cannot approve {stage!r}; {floor!r} or above is required")
            if preparer and actor == preparer:
                raise SeparationOfDutiesError("the preparer cannot approve the same stage")
        return self._append(stage, action, actor, role, state, subject=subject,
                            preparer=preparer, comment=comment)

    def override(self, stage: str, state: Any, actor: str, role: str, reason: str,
                 subject: str | None = None, preparer: str | None = None) -> dict:
        """Approve outside the normal separation rule, with a reason, at manager or above."""
        if self.role_ranks.get(role, 0) < self.role_ranks[self.override_role]:
            raise RoleError(f"an override needs {self.override_role} or above")
        if not str(reason or "").strip():
            raise ValueError("an override needs a reason")
        return self._append(stage, "approved", actor, role, state, subject=subject,
                            preparer=preparer, comment="OVERRIDE: " + str(reason).strip())

    def _required(self, stage: str) -> int:
        if isinstance(self.required_approvals, dict):
            return max(1, int(self.required_approvals.get(stage, 1)))
        return max(1, int(self.required_approvals))

    def status(self, stage: str, state: Any) -> dict:
        rows = self._rows(stage)
        current = fingerprint(stage, state)
        required = self._required(stage)
        if not rows:
            return {"stage": stage, "status": "draft", "actor": None, "at": None,
                    "stale": False, "fingerprint": current,
                    "approvals": 0, "required_approvals": required, "approvers": []}
        last = rows[-1]
        stale = last["fingerprint"] != current
        approvers = sorted({row["actor"] for row in rows
                            if row["action"] == "approved" and row["fingerprint"] == current})
        if last["action"] == "approved":
            if stale:
                status = "reopened"
            elif len(approvers) >= required:
                status = "signed_off"
            else:
                status = "pending"
        elif last["action"] == "rejected":
            status = "rejected"
        else:
            status = "pending"
        return {
            "stage": stage,
            "status": status,
            "actor": last["actor"],
            "at": last["created_at"],
            "stale": stale,
            "fingerprint": current,
            "approvals": len(approvers),
            "required_approvals": required,
            "approvers": approvers,
        }

    def gate(self, requirements: dict[str, Any], required: Iterable[str] | None = None) -> dict:
        """Are the required stages signed off against their current state?

        ``requirements`` is {stage: state}. A stage that is pending, rejected or stale blocks.
        """
        required = list(required if required is not None else requirements.keys())
        statuses = {stage: self.status(stage, requirements[stage]) for stage in requirements}
        blocking = [stage for stage in required
                    if statuses.get(stage, {}).get("status") != "signed_off"]
        return {"ok": not blocking, "blocking": blocking, "statuses": statuses}

    def delegate(self, stage: str, state: Any, actor: str, role: str, to: str,
                 reason: str, subject: str | None = None) -> dict:
        if not str(to or "").strip():
            raise ValueError("delegation needs a recipient")
        if not str(reason or "").strip():
            raise ValueError("delegation needs a reason")
        return self._append(stage, "delegated", actor, role, state,
                            subject=f"to:{to}", comment=str(reason).strip())

    def history(self, stage: str | None = None) -> list[dict]:
        return [dict(row) for row in self._rows(stage)]

    def verify(self) -> tuple[bool, str]:
        previous = GENESIS
        for index, row in enumerate(self._rows()):
            record = {k: row[k] for k in row.keys() if k not in ("hash", "signature")}
            if row["seq"] != index:
                return False, f"entry {index}: bad sequence"
            if row["previous"] != previous:
                return False, f"entry {index}: previous hash does not match"
            if row["hash"] != hashlib.sha256(canonical(record)).hexdigest():
                return False, f"entry {index}: hash does not match its content"
            if self.key and row["signature"]:
                expected = hmac.new(self.key, row["hash"].encode("ascii"), hashlib.sha256).hexdigest()
                if not hmac.compare_digest(expected, row["signature"]):
                    return False, f"entry {index}: signature does not match"
            previous = row["hash"]
        return True, ""
