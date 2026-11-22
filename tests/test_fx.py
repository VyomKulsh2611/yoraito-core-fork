from datetime import date
from decimal import Decimal

import pytest

from yoraito_core.fx import Rate, RateNotFound, RateTable


def table():
    return RateTable([
        Rate("EUR", "USD", Decimal("1.10"), date(2026, 10, 1), "ecb"),
        Rate("EUR", "USD", Decimal("1.12"), date(2026, 10, 31), "ecb"),
    ])


def test_direct_inverse_and_as_of():
    rates = table()
    assert rates.get("EUR", "USD", date(2026, 10, 15)).rate == Decimal("1.10")
    assert rates.get("EUR", "USD", date(2026, 11, 1)).rate == Decimal("1.12")
    inverse = rates.get("USD", "EUR", date(2026, 11, 1))
    assert round(inverse.rate, 4) == Decimal("0.8929")
    assert rates.get("USD", "USD").rate == Decimal("1")


def test_translate():
    rates = table()
    assert rates.translate("100", "EUR", "USD", date(2026, 10, 31)) == Decimal("112.0000")


def test_missing():
    with pytest.raises(RateNotFound):
        table().get("EUR", "GBP")
    with pytest.raises(RateNotFound):
        table().get("EUR", "USD", date(2026, 9, 1))


def test_history_and_validation():
    rates = table()
    assert [r.rate for r in rates.history("USD", "EUR")] == [Decimal("1.10"), Decimal("1.12")]
    with pytest.raises(ValueError):
        Rate("EUR", "USD", Decimal("0"), date(2026, 1, 1))


class FakeProvider:
    def __init__(self, rates):
        self._rates = rates
        self.calls = []

    def rates(self, base, quote, start, end):
        self.calls.append((base, quote, start, end))
        return [r for r in self._rates if r.base == base and r.quote == quote]


def test_add_from_provider():
    from datetime import date as d

    provider = FakeProvider([Rate("GBP", "USD", Decimal("1.25"), d(2026, 10, 1), "test")])
    table = RateTable()
    added = table.add_from_provider(provider, [("GBP", "USD")], d(2026, 10, 1), d(2026, 10, 31))
    assert added == 1
    assert table.get("GBP", "USD").rate == Decimal("1.25")
    assert provider.calls == [("GBP", "USD", d(2026, 10, 1), d(2026, 10, 31))]
