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


def test_date_variance_pass():
    from decimal import Decimal as D

    left = [rec("b1", 100.00, 5)]
    right = [rec("l1", 100.00, 15)]
    rule = Rule(date_window_days=3, date_variance_days=20, amount_tolerance_pct=D("0.05"))
    result = Matcher(rule).match(left, right)
    assert len(result.matches) == 1
    assert result.matches[0].kind == "date_variance"


def test_composite_pass():
    from decimal import Decimal as D

    left = [rec("b1", 105.00, 5, "ACME Corp payment")]
    right = [rec("l1", 100.00, 12, "Acme Corporation payment")]
    rule = Rule(date_window_days=0, composite_amount_pct=D("0.10"), composite_date_days=30)
    result = Matcher(rule).match(left, right)
    assert len(result.matches) == 1
    assert result.matches[0].kind == "composite"
    assert "amount" in result.matches[0].reason


def test_table_adapter_infers_columns():
    from yoraito_core.matching_table import infer_columns, match_tables

    left = [{"transaction_id": "B1", "date": "2026-10-05", "description": "ACME", "amount": "100.00"}]
    right = [{"transaction_id": "L1", "date": "2026-10-05", "description": "ACME", "amount": "100.00"}]
    columns = infer_columns(left[0].keys())
    assert columns.amount == "amount" and columns.id == "transaction_id" and columns.date == "date"
    result = match_tables(left, right)
    assert result.matches[0].left == ("B1",)
    assert result.matches[0].right == ("L1",)
    assert result.matches[0].kind == "exact"


def test_table_adapter_requires_amount():
    from yoraito_core.matching_table import infer_columns

    try:
        infer_columns(["note", "date"])
    except ValueError:
        pass
    else:
        raise AssertionError("expected ValueError")
