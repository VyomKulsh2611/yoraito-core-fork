from datetime import date
from decimal import Decimal

from yoraito_core.matching import Match, Result
from yoraito_core.recon_analysis import age_exceptions, analyze


def test_analyze_result():
    result = Result(
        matches=[Match(("a",), ("1",), "exact", 1.0, ""), Match(("b",), ("2",), "fuzzy", 0.82, "")],
        unmatched_left=["c"], unmatched_right=["3"],
    )
    analysis = analyze(result, review_threshold=0.9)
    assert analysis.matched == 2
    assert analysis.by_kind == {"exact": 1, "fuzzy": 1}
    assert analysis.review_required == 1
    assert analysis.unmatched_left == 1 and analysis.unmatched_right == 1


def test_aging():
    rows = [
        {"date": "2026-10-31", "amount": "10"},
        {"date": "2026-10-15", "amount": "20"},
        {"date": "2026-08-01", "amount": "30"},
        {"date": None, "amount": "5"},
    ]
    aging = age_exceptions(rows, as_of=date(2026, 11, 22))
    assert aging.total == 4
    assert aging.amount == Decimal("65")
    labels = {bucket.label: bucket.count for bucket in aging.buckets}
    assert labels["0-30"] == 1
    assert labels["30-60"] == 1
    assert labels["90+"] == 2
