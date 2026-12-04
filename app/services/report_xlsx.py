"""A report's CSV as an Excel workbook (checklist 10.3).

The statements (P&L, balance sheet) have their own layouts in
a1_report_workbook. Every other report is a plain table: its CSV rows go
into the first sheet as they are, with the numbers kept as numbers so a
column can be summed in Excel.
"""

import csv
import io
import re

import openpyxl
from openpyxl.styles import Font

MIME_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

_NUMBER = re.compile(r"^-?\d+(\.\d+)?$")


def _cell(value: str):
    if _NUMBER.match(value):
        return float(value) if "." in value else int(value)
    return value


def table_workbook(csv_text: str, sheet_title: str) -> bytes:
    """The rows of `csv_text` on one sheet, the first row bold as the header.
    Blank rows are dropped; a cell that reads as a number is stored as one."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet_title[:31]  # Excel's sheet-name limit
    # The CSV opens with a byte-order mark for Excel; it is not part of the data.
    text = csv_text.lstrip("﻿")
    rows = [r for r in csv.reader(io.StringIO(text)) if any(c.strip() for c in r)]
    for i, row in enumerate(rows, start=1):
        for j, value in enumerate(row, start=1):
            cell = ws.cell(row=i, column=j, value=_cell(value.strip()))
            if i == 1:
                cell.font = Font(bold=True)
    ws.freeze_panes = "A2" if rows else None
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
