"""Printed estimate (quote) PDF from a saved estimate and its customer record.

Values are copied from the saved estimate and customer records; nothing here computes tax or
changes any record. Text is escaped, so markup is shown literally. Missing reportlab raises
ExportDependencyError through the shared export check.
"""
import html
import io
from decimal import Decimal, InvalidOperation

from aera.export import ExportDependencyError


def _money(value):
    try:
        return f"{Decimal(str(value)):.2f}"
    except (InvalidOperation, ValueError):
        return str(value if value is not None else "")


def _require():
    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import letter
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    except ImportError as error:
        raise ExportDependencyError("reportlab is required for PDF export") from error
    return colors, letter, getSampleStyleSheet, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def _table(rows, styles, Paragraph, Table, TableStyle, colors, align_last=True):
    cell = lambda value: Paragraph(html.escape(str(value)), styles["BodyText"])
    table = Table([[cell(v) for v in row] for row in rows], repeatRows=1)
    rules = [("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
             ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey)]
    if align_last:
        rules.append(("ALIGN", (-1, 0), (-1, -1), "RIGHT"))
    table.setStyle(TableStyle(rules))
    return table


def estimate_pdf(company_name, estimate, customer):
    """PDF bytes for one saved estimate: header, customer, lines, total, note and footer."""
    colors, letter, getSampleStyleSheet, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle = _require()
    styles = getSampleStyleSheet()
    para = lambda text, style="BodyText": Paragraph(
        html.escape(str(text)).replace("\n", "<br/>"), styles[style])
    number = estimate.get("number") or estimate.get("estimate_id", "")
    story = [para(company_name or "", "Heading2"), para("ESTIMATE", "Title"), para(f"Estimate {number}", "BodyText")]
    status = str(estimate.get("status", "open") or "open")
    if status != "open":
        story.append(Spacer(1, 4))
        story.append(para(f"Status: {status}. This estimate is not an open quote.", "BodyText"))
    customer = customer or {}
    customer_text = str(customer.get("name", "") or "").strip() or "(customer not found)"
    if customer.get("address"):
        customer_text += "\n" + str(customer["address"])
    if customer.get("email"):
        customer_text += "\n" + str(customer["email"])
    meta = [["Field", "Value"],
            ["Date", estimate.get("date", "")],
            ["Expires", estimate.get("expiry_date") or "not set"],
            ["Terms", estimate.get("terms") or "not set"],
            ["Customer", customer_text]]
    story.append(_table(meta, styles, Paragraph, Table, TableStyle, colors, align_last=False))
    story.append(Spacer(1, 12))
    lines = estimate.get("lines") or []
    rows = [["Description", "Amount"]]
    for line in lines:
        if isinstance(line, dict):
            rows.append([line.get("description", ""), _money(line.get("amount"))])
        else:
            rows.append([str(line[0]), _money(line[1])])
    story.append(_table(rows, styles, Paragraph, Table, TableStyle, colors))
    story.append(Spacer(1, 12))
    story.append(_table([["Summary", "Amount"], ["TOTAL", _money(estimate.get("total", "0"))]],
                        styles, Paragraph, Table, TableStyle, colors))
    if str(estimate.get("note", "") or "").strip():
        story.append(Spacer(1, 12))
        story.append(para("Note", "Heading4"))
        story.append(para(estimate["note"]))
    story.append(Spacer(1, 18))
    story.append(para("Not an invoice. Nothing has been posted to the ledger.", "BodyText"))
    buffer = io.BytesIO()
    SimpleDocTemplate(buffer, pagesize=letter, title=f"Estimate {number}").build(story)
    return buffer.getvalue()
