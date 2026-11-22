"""Building a workbook from rows, with the formatting a reviewer expects.

One sheet per table, a frozen header row, an autofilter, sensible widths and a bold header. It is not
a template engine; product-specific layouts stay in the product. It is the shared writer so seven
tools stop inventing their own.

Needs openpyxl: ``pip install 'yoraito-core[excel]'``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Iterable, Mapping

from .files import _headers


def _openpyxl():
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
        return Workbook, Font, PatternFill, Alignment, get_column_letter
    except ImportError as error:
        raise ImportError("excel needs openpyxl: pip install 'yoraito-core[excel]'") from error


class WorkbookBuilder:
    def __init__(self, title: str = "Yoraito") -> None:
        Workbook, _, _, _, _ = _openpyxl()
        self.workbook = Workbook()
        self.workbook.properties.title = title
        self._first = True

    def add_sheet(self, name: str, rows: Iterable[Mapping], headers: list[str] | None = None,
                  freeze: bool = True, autofilter: bool = True) -> None:
        _, Font, PatternFill, Alignment, get_column_letter = _openpyxl()
        rows = list(rows)
        if headers is None:
            headers = list(rows[0].keys()) if rows else []
        if self._first:
            sheet = self.workbook.active
            sheet.title = name[:31]
            self._first = False
        else:
            sheet = self.workbook.create_sheet(name[:31])
        if headers:
            sheet.append(headers)
            for cell in sheet[1]:
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill("solid", fgColor="0B1E3D")
                cell.alignment = Alignment(vertical="center")
        for row in rows:
            sheet.append([row.get(header) for header in headers])
        if freeze and headers:
            sheet.freeze_panes = "A2"
        if autofilter and headers:
            sheet.auto_filter.ref = sheet.dimensions
        for index, header in enumerate(headers, start=1):
            longest = max([len(str(header))] + [len(str(row.get(header, ""))) for row in rows[:200]])
            sheet.column_dimensions[get_column_letter(index)].width = min(60, max(10, longest + 2))

    def save(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        self.workbook.save(target)
        return target


def write_workbook(path: str | Path, sheets: Mapping[str, Iterable[Mapping]],
                   headers: list[str] | None = None, title: str = "Yoraito") -> Path:
    builder = WorkbookBuilder(title=title)
    for name, rows in sheets.items():
        builder.add_sheet(name, rows, headers=headers)
    return builder.save(path)
