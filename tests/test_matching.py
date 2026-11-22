from datetime import date
from decimal import Decimal

from yoraito_core.matching import Matcher, Record, Rule, parse_amount


def rec(id, amount, day=None, description="", reference=""):
    return Record(id=id, amount=Decimal(str(amount)), date=date(2026, 1, day) if day else None,
                  description=description, reference=reference)


def test_exact_match():
    left = [rec("b1", 100, 5, "acme payment", "INV-1")]
    right = [rec("l1", 100, 5, "acme payment", "INV-1")]
    result = Matcher().match(left, right)
    assert len(result.matches) == 1
    assert result.matches[0].kind == "exact"
    assert result.unmatched_left == [] and result.unmatched_right == []


def test_amount_date_window():
    left = [rec("b1", 250.00, 5)]
    right = [rec("l1", 250.00, 7)]
    result = Matcher(Rule(date_window_days=3)).match(left, right)
    assert len(result.matches) == 1
    assert result.matches[0].kind == "amount_date"


def test_outside_window_unmatched():
    left = [rec("b1", 250.00, 5)]
    right = [rec("l1", 250.00, 20)]
    result = Matcher(Rule(date_window_days=3)).match(left, right)
    assert result.matches == []
    assert result.unmatched_left == ["b1"]


def test_fuzzy_description():
    left = [rec("b1", 90, 10, "ACME Corp invoice payment")]
    right = [rec("l1", 90, 10, "Acme Corporation inv payment")]
    result = Matcher(Rule(fuzzy_threshold=0.7)).match(left, right)
    assert len(result.matches) == 1
    assert result.matches[0].kind in {"fuzzy", "amount_date"}  # amount_date may win first
    assert result.matches[0].score > 0.7


def test_split_one_to_many():
    left = [rec("b1", 100, 5)]
    right = [rec("l1", 60, 5), rec("l2", 40, 6), rec("l3", 999, 5)]
    result = Matcher().match(left, right)
    assert len(result.matches) == 1
    assert result.matches[0].kind == "split"
    assert set(result.matches[0].right) == {"l1", "l2"}
    assert result.unmatched_right == ["l3"]


def test_no_double_use():
    left = [rec("b1", 50, 5), rec("b2", 50, 5)]
    right = [rec("l1", 50, 5)]
    result = Matcher().match(left, right)
    assert len(result.matches) == 1
    assert len(result.unmatched_left) == 1


def test_tolerance():
    left = [rec("b1", 100.00, 5, "x", "R1")]
    right = [rec("l1", 100.01, 5, "x", "R1")]
    assert len(Matcher(Rule(tolerance=Decimal("0.01"))).match(left, right).matches) == 1
    assert Matcher(Rule(tolerance=Decimal("0.001"))).match(left, right).matches == []


def test_parse_amount():
    assert parse_amount("$1,234.50") == Decimal("1234.50")
    assert parse_amount("(500)") == Decimal("-500")
