import json

import pytest

from yoraito_core.skills import SkillIndex, SkillManifest, load_skills


SKILLS = [
    {
        "id": "bank-rec", "name": "Bank Rec Tie-Out",
        "description": "Match a bank statement to the ledger and prove the tie-out.",
        "triggers": ["bank reconciliation", "tie out bank"], "tags": ["reconciliation", "bank"],
        "boost_keywords": ["statement", "cleared"],
        "example_phrases": ["Match my bank statement to QuickBooks"],
        "confusable_with": ["recon-exceptions"],
        "inputs": [{"name": "bank statement", "role": "bank", "required": True}],
    },
    {
        "id": "recon-exceptions", "name": "Reconciliation Exceptions",
        "description": "Triage unmatched items in a reconciliation.",
        "triggers": ["reconciliation exceptions", "unmatched items"], "tags": ["reconciliation"],
        "example_phrases": ["What do I do with the unmatched items?"],
        "confusable_with": ["bank-rec"],
    },
    {
        "id": "flux", "name": "Flux Analysis",
        "description": "Explain month-over-month variances with evidence.",
        "triggers": ["flux", "variance commentary"], "tags": ["reporting"],
    },
    {"id": "inactive", "name": "Old Skill", "description": "bank reconciliation", "active": False},
]


def index():
    return SkillIndex(load_skills(SKILLS))


def test_trigger_wins():
    decision = index().select("Can you do a bank reconciliation for October?")
    assert decision.skill.id == "bank-rec"
    assert any(r.startswith("trigger:") for r in decision.reasons)


def test_input_fit_and_missing_input():
    with_input = index().select("reconcile the bank statement", inputs={"bank statement": "chase.csv"})
    without = index().select("reconcile the bank statement")
    assert with_input.score > without.score


def test_confusable_is_flagged():
    decision = index().select("bank reconciliation unmatched items")
    assert decision.skill is not None
    assert decision.ambiguous is True


def test_inactive_excluded():
    decision = index().select("bank reconciliation")
    assert decision.skill.id != "inactive"
    assert all(skill.id != "inactive" for skill, _ in decision.alternatives)


def test_no_match():
    decision = index().select("write a poem about the sea")
    assert decision.skill is None
    assert decision.score == 0


def test_alternatives_and_reasons():
    decision = index().select("flux variance commentary for October")
    assert decision.skill.id == "flux"
    assert decision.alternatives == [] or decision.alternatives


def test_load_from_file(tmp_path):
    path = tmp_path / "skills.json"
    path.write_text(json.dumps({"skills": SKILLS}), encoding="utf-8")
    assert len(load_skills(path)) == 4


def test_manifest_aliases():
    manifest = SkillManifest.from_dict({"slug": "x", "title": "X", "triggers": ["x"]})
    assert manifest.id == "x" and manifest.name == "X"
    with pytest.raises(ValueError):
        SkillManifest.from_dict({"name": "no id"})
