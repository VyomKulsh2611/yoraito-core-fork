import pytest

from yoraito_core.excel import WorkbookBuilder, write_workbook


def test_build_and_reopen(tmp_path):
    pytest.importorskip("openpyxl")
    from openpyxl import load_workbook

    path = write_workbook(tmp_path / "book.xlsx", {
        "Trial balance": [{"account": "1000", "amount": 10}, {"account": "1100", "amount": 20}],
        "Exceptions": [{"item": "x", "reason": "timing"}],
    })
    book = load_workbook(path)
    assert book.sheetnames == ["Trial balance", "Exceptions"]
    sheet = book["Trial balance"]
    assert [cell.value for cell in sheet[1]] == ["account", "amount"]
    assert sheet["A2"].value == "1000"
    assert sheet.freeze_panes == "A2"


def test_builder_title(tmp_path):
    pytest.importorskip("openpyxl")
    from openpyxl import load_workbook

    builder = WorkbookBuilder(title="Close pack")
    builder.add_sheet("Empty", [])
    path = builder.save(tmp_path / "empty.xlsx")
    assert load_workbook(path).properties.title == "Close pack"
