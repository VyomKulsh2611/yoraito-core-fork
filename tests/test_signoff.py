import sqlite3

import pytest

from yoraito_core.signoff import (
    RoleError,
    SeparationOfDutiesError,
    SignoffLedger,
    fingerprint,
)


def ledger(tmp_path, **kwargs):
    return SignoffLedger(tmp_path / "signoff.db", **kwargs)


def test_approve_and_reopen(tmp_path):
    with ledger(tmp_path) as book:
        state = {"tb": "v1", "adjustments": 0}
        book.submit("close", state, actor="ana", role="analyst")
        book.decide("close", state, "approved", actor="raj", role="reviewer")
        assert book.status("close", state)["status"] == "signed_off"
        changed = {"tb": "v2", "adjustments": 0}
        status = book.status("close", changed)
        assert status["status"] == "reopened"
        assert status["stale"] is True


def test_preparer_cannot_approve(tmp_path):
    with ledger(tmp_path) as book:
        state = {"tb": "v1"}
        book.submit("close", state, actor="ana", role="analyst")
        with pytest.raises(SeparationOfDutiesError):
            book.decide("close", state, "approved", actor="ana", role="reviewer", preparer="ana")


def test_role_floor(tmp_path):
    with ledger(tmp_path) as book:
        with pytest.raises(RoleError):
            book.decide("close", {"tb": "v1"}, "approved", actor="ana", role="analyst")


def test_chain_verifies_and_detects_tamper(tmp_path):
    path = tmp_path / "signoff.db"
    with SignoffLedger(path, key=b"k") as book:
        state = {"tb": "v1"}
        book.submit("close", state, actor="ana", role="analyst")
        book.decide("close", state, "approved", actor="raj", role="reviewer")
        ok, why = book.verify()
        assert ok, why
    conn = sqlite3.connect(path)
    conn.execute("UPDATE decisions SET comment='edited' WHERE seq=0")
    conn.commit()
    conn.close()
    with SignoffLedger(path, key=b"k") as book:
        ok, why = book.verify()
        assert not ok


def test_history_is_ordered(tmp_path):
    with ledger(tmp_path) as book:
        state = {"tb": "v1"}
        book.submit("close", state, actor="ana", role="analyst")
        book.decide("close", state, "rejected", actor="raj", role="reviewer", comment="missing support")
        rows = book.history("close")
        assert [r["action"] for r in rows] == ["submitted", "rejected"]
        assert rows[-1]["comment"] == "missing support"


def test_fingerprint_is_stable():
    assert fingerprint("close", {"a": 1}) == fingerprint("close", {"a": 1})
    assert fingerprint("close", {"a": 1}) != fingerprint("close", {"a": 2})


def test_override(tmp_path):
    with ledger(tmp_path) as book:
        state = {"tb": "v1"}
        book.submit("close", state, actor="ana", role="analyst")
        record = book.override("close", state, actor="ana", role="manager", reason="partner approved in writing")
        assert record["comment"].startswith("OVERRIDE:")
        assert book.status("close", state)["status"] == "signed_off"
        with pytest.raises(RoleError):
            book.override("close", state, actor="ana", role="analyst", reason="x")
        with pytest.raises(ValueError):
            book.override("close", state, actor="ana", role="manager", reason="  ")


def test_gate(tmp_path):
    with ledger(tmp_path) as book:
        close = {"tb": "v1"}
        consolidation = {"groups": 2}
        book.decide("close", close, "approved", actor="raj", role="reviewer")
        gate = book.gate({"close": close, "consolidation": consolidation})
        assert not gate["ok"]
        assert gate["blocking"] == ["consolidation"]
        assert gate["statuses"]["close"]["status"] == "signed_off"

        book.decide("consolidation", consolidation, "approved", actor="raj", role="manager")
        assert book.gate({"close": close, "consolidation": consolidation})["ok"] is True

        changed = {"groups": 3}
        gate = book.gate({"close": close, "consolidation": changed})
        assert not gate["ok"] and gate["blocking"] == ["consolidation"]
        assert gate["statuses"]["consolidation"]["status"] == "reopened"


def test_custom_roles_and_override(tmp_path):
    with SignoffLedger(tmp_path / "s.db", min_approval_role="lead",
                       role_ranks={"staff": 1, "lead": 2, "chief": 3}, override_role="chief") as book:
        state = {"v": 1}
        book.decide("x", state, "approved", actor="a", role="lead")
        with pytest.raises(RoleError):
            book.decide("x", state, "approved", actor="b", role="staff")
        record = book.override("x", state, actor="c", role="chief", reason="signed outside the tool")
        assert "OVERRIDE" in record["comment"]


def test_dual_control_and_stage_roles(tmp_path):
    with SignoffLedger(tmp_path / "d.db", required_approvals={"close": 2},
                       stage_roles={"close": "manager"}) as book:
        state = {"tb": "v1"}
        book.decide("close", state, "approved", actor="raj", role="manager")
        assert book.status("close", state)["status"] == "pending"
        assert book.status("close", state)["approvals"] == 1
        book.decide("close", state, "approved", actor="raj", role="manager")
        assert book.status("close", state)["approvals"] == 1
        book.decide("close", state, "approved", actor="sam", role="owner")
        status = book.status("close", state)
        assert status["status"] == "signed_off"
        assert status["approvers"] == ["raj", "sam"]
        assert book.gate({"close": state})["ok"]


def test_stage_role_floor(tmp_path):
    with ledger(tmp_path, stage_roles={"close": "manager"}) as book:
        with pytest.raises(RoleError):
            book.decide("close", {"v": 1}, "approved", actor="r", role="reviewer")


def test_delegation_is_recorded(tmp_path):
    with ledger(tmp_path) as book:
        state = {"v": 1}
        record = book.delegate("close", state, actor="ana", role="analyst", to="raj", reason="on leave")
        assert record["action"] == "delegated"
        assert record["subject"] == "to:raj"
        with pytest.raises(ValueError):
            book.delegate("close", state, actor="ana", role="analyst", to="", reason="x")
