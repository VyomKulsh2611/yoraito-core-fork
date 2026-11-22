from datetime import date

from yoraito_core.matching_fields import (
    FieldMatcher,
    FieldRule,
    date_window,
    exact,
    key,
    numeric_tolerance,
    text_similarity,
)


def test_field_matcher_with_custom_shape():
    left = [
        {"ref": "A1", "value": "100.00", "day": "2026-10-05", "memo": "ACME Corp"},
        {"ref": "A2", "value": "50.00", "day": "2026-10-06", "memo": "Beta"},
    ]
    right = [
        {"id": "B1", "total": "100.01", "posted": "2026-10-07", "note": "Acme Corporation"},
        {"id": "B2", "total": "50.00", "posted": "2026-10-06", "note": "Beta"},
    ]
    matcher = FieldMatcher([
        FieldRule("amount", key("value"), numeric_tolerance(abs_tol="0.05"), weight=2, required=True,
                  right_getter=key("total")),
        FieldRule("date", key("day"), date_window(3), right_getter=key("posted")),
        FieldRule("text", key("memo"), text_similarity(), right_getter=key("note")),
    ], threshold=0.6, left_id_getter=key("ref"), right_id_getter=key("id"))
    result = matcher.match(left, right)
    assert len(result.matches) == 2
    first = next(match for match in result.matches if match.left_id == "A1")
    assert first.right_id == "B1"
    assert "amount" in first.fields


def test_required_field_blocks():
    matcher = FieldMatcher([
        FieldRule("amount", key("amount"), numeric_tolerance(abs_tol="0.01"), required=True),
        FieldRule("name", key("name"), exact()),
    ], threshold=0.5, id_getter=key("id"))
    result = matcher.match([{"id": "1", "amount": "10", "name": "a"}],
                           [{"id": "2", "amount": "99", "name": "a"}])
    assert result.matches == []
    assert result.unmatched_left == ["1"]


def test_one_to_one_and_no_double_use():
    matcher = FieldMatcher([FieldRule("x", key("x"), exact())], threshold=0.9, id_getter=key("id"))
    result = matcher.match([{"id": "1", "x": "a"}, {"id": "2", "x": "a"}], [{"id": "3", "x": "a"}])
    assert len(result.matches) == 1
    assert len(result.unmatched_left) == 1


def test_date_window_scorer():
    score = date_window(5)(date(2026, 10, 1), "2026-10-04")
    assert 0.3 < score < 0.5
    assert date_window(0)(date(2026, 10, 1), date(2026, 10, 2)) == 0.0
