from yoraito_core.matching_verdict import (
    check_match_claim,
    exclusive_sides,
    looks_matched,
    verdict_column,
)

SIDES = {
    "bank": ["id", "bank_date", "bank_amount", "bank_memo"],
    "ledger": ["id", "ledger_date", "ledger_amount", "ledger_account"],
}


def row(status="Matched", **values):
    base = {"match_status": status, "id": "1", "bank_date": "2026-10-01", "bank_amount": 10,
            "bank_memo": "x", "ledger_date": None, "ledger_amount": None, "ledger_account": None}
    base.update(values)
    return base


def test_verdict_helpers():
    assert verdict_column(["id", "match_status"]) == "match_status"
    assert verdict_column(["id", "status"]) is None
    assert looks_matched("Matched")
    assert looks_matched("Reconciled Match")
    assert not looks_matched("Unmatched")
    assert not looks_matched("Bank only")
    assert not looks_matched("Non-Matching")
    assert exclusive_sides(SIDES)[0] == "bank"


def test_one_sided_claim_fails():
    rows = [row() for _ in range(6)]
    claim = check_match_claim(rows, SIDES)
    assert claim and not claim.ok
    assert claim.one_sided == 6 and claim.matched == 6
    assert "only one side" in claim.message
    assert "stacked, not joined" in claim.instruction


def test_two_sided_claim_passes():
    rows = [row(ledger_date="2026-10-01", ledger_amount=10, ledger_account="1000") for _ in range(6)]
    claim = check_match_claim(rows, SIDES)
    assert claim and claim.ok and claim.one_sided == 0


def test_too_few_rows_or_no_verdict():
    assert check_match_claim([row() for _ in range(3)], SIDES) is None
    rows = [{key: value for key, value in row().items() if key != "match_status"} for _ in range(6)]
    assert check_match_claim(rows, SIDES) is None


def test_sides_need_two_exclusive_columns():
    weak = {"a": ["id", "shared", "a_one"], "b": ["id", "shared", "b_one"]}
    assert exclusive_sides(weak) is None
