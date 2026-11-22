
from yoraito_core.audit import audit


ROWS = [
    {"id": "1", "amount": "100.00", "date": "2026-01-05", "ref": "A"},
    {"id": "2", "amount": "250.50", "date": "2026-01-06", "ref": "B"},
    {"id": "3", "amount": "", "date": "not-a-date", "ref": "A"},
]


def test_completeness_and_range():
    result = audit(ROWS, [
        {"type": "completeness", "field": "amount", "action_on_fail": "reject"},
        {"type": "range", "field": "amount", "parameters": {"min": 0, "max": 1000}, "action_on_fail": "reject"},
    ])
    assert not result.passed
    assert any(f.field == "amount" and f.row == 2 for f in result.violations)


def test_duplicates():
    result = audit(ROWS, [{"type": "duplicates", "field": "ref", "action_on_fail": "reject"}])
    assert not result.passed
    assert result.violations[0].row == 2


def test_pattern_and_date():
    result = audit(ROWS, [
        {"type": "pattern", "field": "id", "parameters": {"pattern": r"^\d+$"}, "action_on_fail": "reject"},
        {"type": "date_valid", "field": "date", "action_on_fail": "reject"},
    ])
    assert not result.passed
    assert any(f.field == "date" and f.row == 2 for f in result.violations)


def test_sum_and_tolerance():
    rows = [{"amount": "10.00"}, {"amount": "20.00"}]
    assert audit(rows, [{"type": "sum", "field": "amount", "parameters": {"expected": 30}}]).passed
    assert not audit(rows, [{"type": "sum", "field": "amount", "parameters": {"expected": 30.5}, "action_on_fail": "reject"}]).passed


def test_sum_match():
    rows = [{"debits": "10", "credits": "10"}, {"debits": "5", "credits": "6"}]
    result = audit(rows, [{"type": "sum_match", "parameters": {"left": ["debits"], "right": ["credits"]}, "action_on_fail": "reject"}])
    assert not result.passed
    assert result.violations[0].row == 1


def test_warning_does_not_fail():
    result = audit(ROWS, [{"type": "pattern", "field": "id", "parameters": {"pattern": r"^Z"}, "action_on_fail": "flag"}])
    assert result.passed
    assert result.summary["warnings"] == 3


def test_unknown_rule_is_a_warning():
    result = audit(ROWS, [{"type": "not_a_rule"}])
    assert result.passed
    assert result.warnings


def test_silent_zero_rows():
    from yoraito_core.audit import silent_zero_rows

    rows = [
        {"hours": "8", "amount": "0"},
        {"hours": "8", "amount": None},
        {"hours": "0", "amount": "0"},
        {"hours": None, "amount": "500"},
        {"hours": "4", "amount": "400"},
    ]
    flagged = silent_zero_rows(rows)
    assert len(flagged) == 2
    assert all(float(row["hours"]) > 0 for row in flagged)


def test_silent_zero_needs_columns():
    from yoraito_core.audit import silent_zero_rows

    assert silent_zero_rows([{"note": "x", "amount": 0}]) == []
    assert silent_zero_rows([], "amount", "hours") == []


def test_custom_check_registration():
    from yoraito_core.audit import Finding, register_check

    def even_check(rows, rule, params, fields):
        field = rule.get("field")
        return [Finding(row=i, field=field, value=row.get(field), rule="even", message="odd")
                for i, row in enumerate(rows) if int(row.get(field, 0)) % 2]

    register_check("even", even_check)
    result = audit([{"n": 1}, {"n": 2}], [{"type": "even", "field": "n", "action_on_fail": "reject"}])
    assert not result.passed
    assert result.violations[0].row == 0
