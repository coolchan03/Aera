"""Report exports (CSV, HTML). Values come from the same report object, so exports tie to the report."""
import csv
import html
import io
from decimal import Decimal


def profit_and_loss_rows(report):
    rows = [["Section", "Account", "Amount"]]
    for account, figure in sorted(report.income.items()):
        rows.append(["Income", account, f"{figure.amount:.2f}"])
    for account, figure in sorted(report.expenses.items()):
        rows.append(["Expense", account, f"{figure.amount:.2f}"])
    rows.append(["Net income", "", f"{report.net_income:.2f}"])
    return rows


def to_csv(rows):
    buffer = io.StringIO()
    csv.writer(buffer, lineterminator="\n").writerows(rows)
    return buffer.getvalue()


def to_html(rows, title):
    head, body = rows[0], rows[1:]
    cell = lambda tag, value: f"<{tag}>{html.escape(str(value))}</{tag}>"
    lines = [f"<!DOCTYPE html><html><head><meta charset=\"utf-8\"><title>{html.escape(title)}</title></head><body>",
             f"<h1>{html.escape(title)}</h1><table>",
             "<tr>" + "".join(cell("th", h) for h in head) + "</tr>"]
    lines += ["<tr>" + "".join(cell("td", v) for v in row) + "</tr>" for row in body]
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


def to_xlsx(rows, title):
    """XLSX bytes. The first row is a header; amount-looking cells in later rows are written as numbers."""
    try:
        import openpyxl
    except ImportError as error:
        raise ExportDependencyError("openpyxl is required for XLSX export") from error
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = title[:31]
    for index, row in enumerate(rows):
        values = []
        for column, value in enumerate(row):
            if index > 0 and column == len(row) - 1 and _is_amount(value):
                values.append(float(Decimal(value)))
            else:
                values.append(value if value != "" else None)
        sheet.append(values)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def to_pdf(rows, title):
    """PDF bytes: a title and a simple table. Source text is escaped so markup is shown literally."""
    try:
        from reportlab.lib.pagesizes import letter
        from reportlab.lib import colors
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Table, TableStyle
    except ImportError as error:
        raise ExportDependencyError("reportlab is required for PDF export") from error
    styles = getSampleStyleSheet()
    cell = lambda value: Paragraph(html.escape(str(value)), styles["BodyText"])
    table = Table([[cell(v) for v in row] for row in rows], repeatRows=1)
    table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
                               ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                               ("ALIGN", (-1, 0), (-1, -1), "RIGHT")]))
    buffer = io.BytesIO()
    SimpleDocTemplate(buffer, pagesize=letter, title=title).build(
        [Paragraph(html.escape(title), styles["Title"]), table])
    return buffer.getvalue()
