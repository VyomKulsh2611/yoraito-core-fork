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


def test_headerless_and_custom_header_row(tmp_path):
    from yoraito_core.files import TableOptions

    path = tmp_path / "noheader.csv"
    path.write_text("1000,10\n1100,20\n", encoding="utf-8")
    rows = read_csv(path, options=TableOptions(header_row=None))
    assert rows == [{"column_1": "1000", "column_2": "10"}, {"column_1": "1100", "column_2": "20"}]

    two = tmp_path / "two.csv"
    two.write_text("Report\naccount,amount\n1000,10\n", encoding="utf-8")
    rows = read_csv(two, options=TableOptions(header_row=1))
    assert rows == [{"account": "1000", "amount": "10"}]


def test_sheet_selection(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    path = tmp_path / "book.xlsx"
    wb = openpyxl.Workbook()
    wb.active.title = "First"
    wb.active.append(["a"])
    wb.active.append([1])
    second = wb.create_sheet("Second")
    second.append(["b"])
    second.append([2])
    wb.save(path)
    from yoraito_core.files import TableOptions

    assert read_xlsx(path, options=TableOptions(sheet="Second")) == [{"b": 2}]
    assert read_xlsx(path, options=TableOptions(sheet=1)) == [{"b": 2}]


def test_register_reader(tmp_path):
    from yoraito_core.files import register_reader

    path = tmp_path / "x.custom"
    path.write_text("hello", encoding="utf-8")
    register_reader("custom", lambda p, o: [{"custom": p.read_text(encoding="utf-8")}])
    # detect_kind does not know the suffix, so route by kind explicitly through the registry
    from yoraito_core import files
    assert "custom" in files.READERS
