"""Reading and writing tabular files, with optional spreadsheet and PDF support.

CSV is standard library. XLSX needs openpyxl, PDF text needs pypdf, both behind the ``files`` extra.

The default is one header row and one sheet, because that is the common case. When it is not, pass
``TableOptions``: a different header row, no header, a named or numbered sheet, a delimiter, an
encoding. Add a format with ``register_reader`` rather than editing this module.

Everything returns a list of dictionaries with string headers. A date stays a date, a number stays a
number, and a blank cell is ``None``.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

_TABLE_SUFFIXES = {".csv", ".tsv", ".xlsx", ".xlsm"}


@dataclass(frozen=True)
class TableOptions:
    header_row: int | None = 0     # None means there is no header; columns become column_1, column_2
    sheet: str | int | None = None
    delimiter: str | None = None
    encoding: str = "utf-8-sig"
    sniff: bool = True


READERS: dict[str, Callable[[str | Path, TableOptions], list[dict]]] = {}


def register_reader(kind: str, reader: Callable[[str | Path, TableOptions], list[dict]]) -> None:
    """Register a reader for another suffix or format."""
    READERS[kind] = reader


def detect_kind(path: str | Path) -> str:
    suffix = Path(path).suffix.lower()
    return {
        ".csv": "csv", ".tsv": "tsv", ".xlsx": "xlsx", ".xlsm": "xlsx", ".pdf": "pdf",
    }.get(suffix, "unknown")


def _headers(values: Iterable[Any]) -> list[str]:
    headers, seen = [], {}
    for index, value in enumerate(values):
        name = str(value).strip() if value not in (None, "") else f"column_{index + 1}"
        if name in seen:
            seen[name] += 1
            name = f"{name}_{seen[name]}"
        else:
            seen[name] = 0
        headers.append(name)
    return headers


def _rows_to_dicts(values: list[list[Any]], options: TableOptions) -> list[dict]:
    if not values:
        return []
    if options.header_row is None:
        width = max(len(row) for row in values)
        headers = [f"column_{i + 1}" for i in range(width)]
        body = values
    else:
        index = max(0, options.header_row)
        headers = _headers(values[index])
        body = values[index + 1:]
    out = []
    for row in body:
        if not any(cell not in (None, "") for cell in row):
            continue
        out.append({headers[i]: (row[i] if i < len(row) else None) for i in range(len(headers))})
    return out


def read_csv(path: str | Path, delimiter: str | None = None, encoding: str = "utf-8-sig",
             options: TableOptions | None = None) -> list[dict]:
    options = options or TableOptions(delimiter=delimiter, encoding=encoding)
    with Path(path).open("r", encoding=options.encoding, newline="") as fh:
        sample = fh.read(4096)
        fh.seek(0)
        delimiter = options.delimiter
        if delimiter is None and options.sniff:
            try:
                delimiter = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
            except csv.Error:
                delimiter = "\t" if Path(path).suffix.lower() == ".tsv" else ","
        if delimiter is None:
            delimiter = ","
        reader = csv.reader(fh, delimiter=delimiter)
        values = [list(row) for row in reader]
    return _rows_to_dicts(values, options)


def write_csv(path: str | Path, rows: Iterable[Mapping], fieldnames: list[str] | None = None) -> Path:
    rows = list(rows)
    if fieldnames is None:
        fieldnames = list(rows[0].keys()) if rows else []
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({name: row.get(name) for name in fieldnames})
    return target


def read_xlsx(path: str | Path, sheet: str | int | None = None,
              options: TableOptions | None = None) -> list[dict]:
    try:
        from openpyxl import load_workbook
    except ImportError as error:
        raise ImportError("read_xlsx needs openpyxl: pip install 'yoraito-core[files]'") from error
    options = options or TableOptions(sheet=sheet)
    workbook = load_workbook(Path(path), read_only=True, data_only=True)
    if options.sheet is None:
        worksheet = workbook.worksheets[0]
    elif isinstance(options.sheet, int):
        worksheet = workbook.worksheets[options.sheet]
    else:
        worksheet = workbook[options.sheet]
    values = [list(row) for row in worksheet.iter_rows(values_only=True)]
    workbook.close()
    return _rows_to_dicts(values, options)


def read_table(path: str | Path, sheet: str | int | None = None,
               options: TableOptions | None = None) -> list[dict]:
    kind = detect_kind(path)
    options = options or TableOptions(sheet=sheet)
    reader = READERS.get(kind)
    if reader is None:
        raise ValueError(f"no reader for {path} (kind {kind!r})")
    return reader(path, options)


def read_pdf_text(path: str | Path) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as error:
        raise ImportError("read_pdf_text needs pypdf: pip install 'yoraito-core[files]'") from error
    reader = PdfReader(str(path))
    return "\n".join((page.extract_text() or "") for page in reader.pages)


register_reader("csv", lambda path, options: read_csv(path, options=options))
register_reader("tsv", lambda path, options: read_csv(path, options=TableOptions(
    header_row=options.header_row, sheet=options.sheet, delimiter=options.delimiter or "\t",
    encoding=options.encoding, sniff=options.sniff)))
register_reader("xlsx", lambda path, options: read_xlsx(path, options=options))
