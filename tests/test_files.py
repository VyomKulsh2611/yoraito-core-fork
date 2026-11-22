import pytest

from yoraito_core.files import detect_kind, read_csv, read_table, read_xlsx, write_csv


def test_csv_round_trip(tmp_path):
    path = tmp_path / "rows.csv"
    write_csv(path, [{"account": "1000", "amount": "10.00"}, {"account": "1100", "amount": "20.00"}])
    rows = read_csv(path)
    assert rows == [{"account": "1000", "amount": "10.00"}, {"account": "1100", "amount": "20.00"}]


def test_header_cleanup(tmp_path):
    path = tmp_path / "dup.csv"
    path.write_text("a,,a\n1,2,3\n", encoding="utf-8")
    rows = read_csv(path)
    assert list(rows[0].keys()) == ["a", "column_2", "a_1"]


def test_detect_kind():
    assert detect_kind("x.csv") == "csv"
    assert detect_kind("x.tsv") == "tsv"
    assert detect_kind("x.xlsx") == "xlsx"
    assert detect_kind("x.pdf") == "pdf"
    assert detect_kind("x.txt") == "unknown"


def test_xlsx_round_trip(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    path = tmp_path / "rows.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["account", "amount"])
    ws.append(["1000", 10.5])
    wb.save(path)
    rows = read_xlsx(path)
    assert rows == [{"account": "1000", "amount": 10.5}]
    assert read_table(path) == rows


def test_unreadable(tmp_path):
    with pytest.raises(ValueError):
        read_table(tmp_path / "x.txt")
