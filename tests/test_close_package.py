from yoraito_core.close_package import ClosePackage, validate_close_package


def build(tmp_path, signed=True):
    package = ClosePackage("yoraito-close", "2026-10", entity="Acme Inc", version="1.0")
    bank = tmp_path / "bank.csv"
    bank.write_text("a,b\n1,2\n", encoding="utf-8")
    package.add_file(bank, "bank recs")
    package.add_record("close", "signoff", {"by": "raj", "at": "2026-11-05"})
    package.add_record("close", "review", {"by": "ana"})
    return package.write(tmp_path / "close.zip", key=b"k" if signed else None)


def test_valid_package(tmp_path):
    path = build(tmp_path)
    report = validate_close_package(path, key=b"k", required_sections=["bank recs", "close"], require_signed=True)
    assert report["ok"], report["errors"]
    assert report["period"] == "2026-10"
    assert report["sections"] == ["bank recs", "close"]


def test_missing_section_and_signature(tmp_path):
    path = build(tmp_path, signed=False)
    report = validate_close_package(path, required_sections=["trial balance"], require_signed=True)
    assert not report["ok"]
    assert any("missing section" in error for error in report["errors"])
    assert any("not signed" in error for error in report["errors"])


def test_empty_section(tmp_path):
    package = ClosePackage("t", "2026-10")
    package.section("empty")
    path = package.write(tmp_path / "p.zip")
    report = validate_close_package(path, required_sections=["empty"])
    assert not report["ok"]
    assert any("empty section" in error for error in report["errors"])
