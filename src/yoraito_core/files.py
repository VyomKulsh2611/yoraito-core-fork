"""Reading and writing tabular files, with optional spreadsheet and PDF support.

CSV is standard library. XLSX needs openpyxl, PDF text needs pypdf, both behind the ``files`` extra.
The output is always a list of dictionaries with string headers, which is what the matcher, the
auditor and the tools consume.

The reader does not guess types beyond what the parser returns. A date stays a date, a number stays a
number, and a blank cell is ``None``.
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any, Iterable, Mapping

_TABLE_SUFFIXES = {".csv", ".tsv", ".xlsx", ".xlsm"}


def detect_kind(path: str | Path) -> str:
    suffix = Path(path).suffix.lower()
    if suffix == ".csv":
        return "csv"
    if suffix == ".tsv":
        return "tsv"
    if suffix in {".xlsx", ".xlsm"}:
        return "xlsx"
    if suffix == ".pdf":
        return "pdf"
    return "unknown"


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


def read_csv(path: str | Path, delimiter: str | None = None, encoding: str = "utf-8-sig") -> list[dict]:
    with Path(path).open("r", encoding=encoding, newline="") as fh:
        sample = fh.read(4096)
        fh.seek(0)
        if delimiter is None:
            try:
                delimiter = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
            except csv.Error:
                delimiter = "\t" if Path(path).suffix.lower() == ".tsv" else ","
        reader = csv.reader(fh, delimiter=delimiter)
        rows = list(reader)
    if not rows:
        return []
    headers = _headers(rows[0])
    out = []
    for row in rows[1:]:
        if not any(cell.strip() for cell in row):
            continue
        out.append({headers[i]: (row[i] if i < len(row) else None) for i in range(len(headers))})
    return out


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


def read_xlsx(path: str | Path, sheet: str | None = None) -> list[dict]:
    try:
        from openpyxl import load_workbook
    except ImportError as error:
        raise ImportError("read_xlsx needs openpyxl: pip install 'yoraito-core[files]'") from error
    workbook = load_workbook(Path(path), read_only=True, data_only=True)
    worksheet = workbook[sheet] if sheet else workbook.worksheets[0]
    values = list(worksheet.iter_rows(values_only=True))
    workbook.close()
    if not values:
        return []
    headers = _headers(values[0])
    out = []
    for row in values[1:]:
        if not any(cell not in (None, "") for cell in row):
            continue
        out.append({headers[i]: (row[i] if i < len(row) else None) for i in range(len(headers))})
    return out


def read_table(path: str | Path, sheet: str | None = None) -> list[dict]:
    kind = detect_kind(path)
    if kind in {"csv", "tsv"}:
        return read_csv(path, delimiter="\t" if kind == "tsv" else None)
    if kind == "xlsx":
        return read_xlsx(path, sheet=sheet)
    raise ValueError(f"not a table: {path}")


def read_pdf_text(path: str | Path) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as error:
        raise ImportError("read_pdf_text needs pypdf: pip install 'yoraito-core[files]'") from error
    reader = PdfReader(str(path))
    return "\n".join((page.extract_text() or "") for page in reader.pages)
