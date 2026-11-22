"""A wheel smoke test: the standard-library primitives import and work with no extras."""
from datetime import date
from decimal import Decimal

from yoraito_core.evidence import EvidencePack
from yoraito_core.matching import Matcher, Record
from yoraito_core.period import FourFourFiveScheme
from yoraito_core.signoff import SignoffLedger

pack = EvidencePack(tool="smoke")
pack.add_bytes("a.txt", b"a")
assert EvidencePack.verify(pack.write("/tmp/yoraito-smoke.zip"))["ok"]

records = [Record("1", Decimal("10"), date(2026, 1, 1), "a")]
assert Matcher().match(records, records).matches

assert FourFourFiveScheme().bounds("2026-P01")[0] == date(2026, 1, 1)

with SignoffLedger("/tmp/yoraito-smoke.db") as book:
    book.decide("x", {"v": 1}, "approved", actor="a", role="reviewer")
    assert book.status("x", {"v": 1})["status"] == "signed_off"

print("smoke ok")
