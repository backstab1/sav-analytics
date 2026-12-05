"""Write imported text literally. Trusted links and formulas are explicit."""
from __future__ import annotations

from typing import Any

import xlsxwriter
from xlsxwriter.worksheet import Worksheet


def _write_text(
    sheet: Worksheet, row: int, column: int, value: str, cell_format: Any = None,
) -> int:
    if not value:
        return sheet.write_blank(row, column, None, cell_format)
    return sheet.write_string(row, column, value, cell_format)


class LiteralWorksheet(Worksheet):
    def __init__(self) -> None:
        super().__init__()
        self.add_write_handler(str, _write_text)


def literal_workbook(output: Any) -> Any:
    workbook = xlsxwriter.Workbook(
        output, {"in_memory": True, "strings_to_formulas": False, "strings_to_urls": False}
    )
    workbook.worksheet_class = LiteralWorksheet
    return workbook
