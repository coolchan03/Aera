"""Report exports (CSV, HTML). Values come from the same report object, so exports tie to the report."""
import base64
import csv
import html
import io
import re
from decimal import Decimal


def profit_and_loss_rows(report):
    rows = [["Section", "Account", "Amount"]]
    for account, figure in sorted(report.income.items()):
        rows.append(["Income", account, f"{figure.amount:.2f}"])
    for account, figure in sorted(report.expenses.items()):
        rows.append(["Expense", account, f"{figure.amount:.2f}"])
    rows.append(["Net income", "", f"{report.net_income:.2f}"])
    return rows


def _runs_as_formula(value):
    """Text a spreadsheet would execute, such as a customer named "=HYPERLINK(...)". Numbers are left alone."""
    return isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r") and not _is_amount(value)


def to_csv(rows):
    buffer = io.StringIO()
    csv.writer(buffer, lineterminator="\n").writerows(
        [["'" + v if _runs_as_formula(v) else v for v in row] for row in rows])
    return buffer.getvalue()


def _logo_tag(logo):
    if not logo:
        return ""
    kind = "png" if logo[:4] == b"\x89PNG" else "jpeg"
    return (f'<img alt="Logo" style="max-width:2in;max-height:1in" '
            f'src="data:image/{kind};base64,{base64.b64encode(logo).decode("ascii")}">')


_HTML_STYLE = ("<style>body{font-family:sans-serif;margin:2em}table{border-collapse:collapse}"
               "th,td{border:1px solid #999;padding:4px 8px;text-align:left;vertical-align:top}"
               "th{background:#ddd}.n{text-align:right}.t{font-weight:bold}"
               "@media print{body{margin:0}thead{display:table-header-group}}</style>")


def to_html(rows, title, *, logo=b""):
    head, body = rows[0], rows[1:]
    cell = lambda tag, value: f"<{tag}>{html.escape(str(value))}</{tag}>"
    lines = [f"<!DOCTYPE html><html><head><meta charset=\"utf-8\"><title>{html.escape(title)}</title>" + _HTML_STYLE
             + "</head><body>",
             _logo_tag(logo) + f"<h1>{html.escape(title)}</h1><table>",
             "<thead><tr>" + "".join(cell("th", h) for h in head) + "</tr></thead>"]
    for row in body:
        total = ' class="t"' if _is_total(row, len(row) - 1) else ""
        cells = "".join(f'<td class="n">{html.escape(str(v))}</td>' if i and _is_amount(str(v)) else cell("td", v)
                        for i, v in enumerate(row))
        lines.append(f"<tr{total}>{cells}</tr>")
    lines.append("</table></body></html>")
    return "\n".join(lines)


class ExportDependencyError(RuntimeError):
    """A required export library is not installed; the export fails closed rather than degrading."""


def _is_amount(text):
    try:
        Decimal(text)
    except Exception:
        return False
    return text.strip() != ""


def to_xlsx(rows, title, *, amount_columns=1):
    """XLSX bytes. The first row is a header; amount-looking cells in the last amount_columns columns of
    later rows are written as numbers."""
    try:
        import openpyxl
    except ImportError as error:
        raise ExportDependencyError("openpyxl is required for XLSX export") from error
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = re.sub(r"[\\/*?:\[\]]", " ", title)[:31].strip() or "Report"  # characters Excel refuses
    for index, row in enumerate(rows):
        values = []
        for column, value in enumerate(row):
            if index > 0 and column >= len(row) - amount_columns and _is_amount(value):
                values.append(float(Decimal(value)))
            else:
                values.append(value if value != "" else None)
        sheet.append(values)
        for cell in sheet[sheet.max_row]:
            if isinstance(cell.value, str) and cell.value.startswith("="):
                cell.data_type = "s"  # shown as typed, never calculated
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    sheet.freeze_panes = "A2"
    for column in range(len(rows[0])):
        longest = max((len(str(row[column])) for row in rows if column < len(row)), default=0)
        sheet.column_dimensions[get_column_letter(column + 1)].width = min(max(longest + 2, 10), 60)
    for row in sheet.iter_rows(min_row=2):
        for cell in row:
            if isinstance(cell.value, float):
                cell.number_format = "#,##0.00"
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


PDF_AMOUNTS_PER_TABLE = 6


def _is_total(row, labels):
    """A total or result line, printed in bold."""
    return any(str(value).startswith(("Total", "Net income", "Closing balance", "Balance due"))
               for value in row[:labels])


def to_pdf(rows, title, *, amount_columns=1, logo=b""):
    """PDF bytes: a title and a simple table. Source text is escaped so markup is shown literally.
    A table with many amount columns is split, repeating the label columns, so none runs off the page."""
    try:
        from reportlab.lib.pagesizes import letter
        from reportlab.lib import colors
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    except ImportError as error:
        raise ExportDependencyError("reportlab is required for PDF export") from error
    styles = getSampleStyleSheet()
    from reportlab.lib.styles import ParagraphStyle
    left = styles["BodyText"]
    right = ParagraphStyle("Amount", parent=left, alignment=2)  # money columns line up on the right
    width = len(rows[0])
    labels = max(width - amount_columns, 0)
    story = [Paragraph(html.escape(title), styles["Title"])]
    if logo:
        from reportlab.lib.utils import ImageReader
        from reportlab.platypus import Image
        width_px, height_px = ImageReader(io.BytesIO(logo)).getSize()
        scale = min(144 / width_px, 72 / height_px, 1)  # at most 2 inches by 1
        story.insert(0, Image(io.BytesIO(logo), width=width_px * scale, height=height_px * scale, hAlign="LEFT"))
    for first in range(labels, width, PDF_AMOUNTS_PER_TABLE):
        keep = list(range(labels)) + list(range(first, min(first + PDF_AMOUNTS_PER_TABLE, width)))
        def cell(row, column, index):
            text = html.escape(str(row[column]))
            if index and _is_total(row, labels):
                text = f"<b>{text}</b>"
            return Paragraph(text, right if column >= labels else left)
        table = Table([[cell(row, i, index) for i in keep] for index, row in enumerate(rows)], repeatRows=1)
        table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
                                   ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                                   ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        story += [table, Spacer(1, 12)]
    buffer = io.BytesIO()
    SimpleDocTemplate(buffer, pagesize=letter, title=title).build(story)
    return buffer.getvalue()
