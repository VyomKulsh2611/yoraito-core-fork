from decimal import Decimal

import pytest

from yoraito_core.currency import (
    aggregate_balances,
    from_scaled,
    functional_currency,
    normalize_currency,
    shared_currency,
    to_scaled,
)


def test_codes():
    assert normalize_currency("usd") == "USD"
    assert normalize_currency("US$") is None
    assert shared_currency(["USD", "usd"]) == ("USD", 1)
    assert shared_currency(["USD", "EUR"]) == (None, 2)
    assert functional_currency(["USD", "EUR"], "GBP") == "GBP"
    assert functional_currency(["EUR", "USD"]) == "EUR"


def test_scaled_round_trip():
    assert to_scaled("10.1234") == 101234
    assert from_scaled(101234) == Decimal("10.1234")
    assert to_scaled("10.12345") == 101235
    assert from_scaled(0) == Decimal("0.0000")


def test_aggregate():
    rows = [
        {"amount": "10.00", "currency": "USD", "status": "posted"},
        {"amount": "5.50", "currency": "USD", "status": "posted"},
        {"amount": "99", "currency": "USD", "status": "void"},
        {"amount": "7", "currency": "EUR", "status": "posted"},
        {"amount": None, "currency": "USD", "status": "posted"},
    ]
    balances = aggregate_balances(rows)
    assert balances["USD"].amount == Decimal("15.5000")
    assert balances["USD"].rows == 2
    assert balances["EUR"].amount == Decimal("7.0000")
