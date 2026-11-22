"""A reference use of core for one close: match, analyse, sign off, package.

Run it from the repository: ``python examples/reference_close.py``.
It uses only the standard library and core, and it writes to a temporary directory.
"""

from __future__ import annotations

import tempfile
from datetime import date
from pathlib import Path

from yoraito_core.close_package import ClosePackage, validate_close_package
from yoraito_core.matching_fields import FieldMatcher, FieldRule, date_window, key, numeric_tolerance, text_similarity
from yoraito_core.recon_analysis import age_exceptions, analyze
from yoraito_core.signoff import SignoffLedger


def run(workdir: Path) -> dict:
    bank = [
        {"id": "B1", "amount": "100.00", "date": "2026-10-05", "memo": "ACME Corp"},
        {"id": "B2", "amount": "50.00", "date": "2026-10-06", "memo": "Beta"},
        {"id": "B3", "amount": "25.00", "date": "2026-09-30", "memo": "Old item"},
    ]
    ledger = [
        {"ref": "L1", "total": "100.00", "posted": "2026-10-05", "note": "Acme Corporation"},
        {"ref": "L2", "total": "50.00", "posted": "2026-10-06", "note": "Beta"},
    ]
    matcher = FieldMatcher([
        FieldRule("amount", key("amount"), numeric_tolerance(abs_tol="0.01"), weight=2, required=True,
                  right_getter=key("total")),
        FieldRule("date", key("date"), date_window(3), right_getter=key("posted")),
        FieldRule("text", key("memo"), text_similarity(), right_getter=key("note")),
    ], threshold=0.7, left_id_getter=key("id"), right_id_getter=key("ref"))
    result = matcher.match(bank, ledger)
    assert len(result.matches) == 2, result
    assert result.unmatched_left == ["B3"]

    analysis = analyze(result)
    assert analysis.matched == 2 and analysis.unmatched_left == 1

    aging = age_exceptions([bank[2]], as_of=date(2026, 11, 22))
    assert aging.total == 1

    ledger_file = workdir / "bank.csv"
    ledger_file.write_text("id,amount,date\nB1,100.00,2026-10-05\nB2,50.00,2026-10-06\n", encoding="utf-8")
    package = ClosePackage("reference-close", "2026-10", entity="Demo Co", version="1.0")
    package.add_file(ledger_file, "bank recs")
    package.add_record("bank recs", "match:B1", {"right": "L1", "score": result.matches[0].score})
    package.add_record("close", "signoff", {"by": "controller"})
    pack_path = package.write(workdir / "close.zip", key=b"reference-key-32-bytes-long!!!!")
    report = validate_close_package(pack_path, key=b"reference-key-32-bytes-long!!!!",
                                   required_sections=["bank recs", "close"], require_signed=True)
    assert report["ok"], report["errors"]

    with SignoffLedger(workdir / "signoff.db") as book:
        state = {"period": "2026-10", "tb": "v1"}
        book.decide("close", state, "approved", actor="controller", role="reviewer")
        assert book.status("close", state)["status"] == "signed_off"

    return {"matches": len(result.matches), "exceptions": result.unmatched_left,
            "pack": str(pack_path), "analysis": analysis.to_dict(), "aging": aging.to_dict()}


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        print(run(Path(directory)))
