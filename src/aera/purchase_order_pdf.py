"""Printed purchase order PDF from a saved purchase order record.

Values are copied from the saved purchase order and vendor records; nothing here computes amounts,
changes any record or posts to the ledger. Text is escaped, so markup is shown literally. Missing
reportlab raises ExportDependencyError through the shared export check.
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


def purchase_order_pdf(company_name, po, vendor):
    """PDF bytes for one saved purchase order: number, vendor, lines and total. Never posts."""
    colors, letter, getSampleStyleSheet, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle = _require()
    styles = getSampleStyleSheet()
    para = lambda text, style="BodyText": Paragraph(html.escape(str(text)).replace("\n", "<br/>"), styles[style])
    number = str(po.get("number") or po.get("po_id") or "")
    vendor = vendor if isinstance(vendor, dict) else {}
    vendor_name = str(vendor.get("name") or "").strip()
    vendor_text = vendor_name if vendor_name else "(vendor not found)"
    if vendor.get("address"):
        vendor_text += "\n" + str(vendor["address"])
    story = [para(company_name or "", "Heading2"), para("PURCHASE ORDER", "Title"),
             para(f"Purchase order {number}", "BodyText"), Spacer(1, 6)]
    meta = [["Field", "Value"],
            ["Vendor", vendor_text],
            ["Date", po.get("date", "")],
            ["Terms", po.get("terms") or "not set"],
            ["Due date", po.get("due_on") or "not set"],
            ["Status", po.get("status", "")]]
    story.append(_table(meta, styles, Paragraph, Table, TableStyle, colors, align_last=False))
    story.append(Spacer(1, 12))
    lines = po.get("lines") or []
    if lines:
        rows = [["Description", "Amount"]] + [[line[0], _money(line[1])] for line in lines]
    else:
        rows = [["Description", "Amount"], ["Purchase order", _money(po.get("total"))]]
    story.append(_table(rows, styles, Paragraph, Table, TableStyle, colors))
    story.append(Spacer(1, 12))
    totals = [["Summary", "Amount"], ["TOTAL", _money(po.get("total"))]]
    story.append(_table(totals, styles, Paragraph, Table, TableStyle, colors))
    if po.get("note"):
        story.append(Spacer(1, 12))
        story.append(para(f"Note: {po['note']}"))
    story.append(Spacer(1, 12))
    story.append(para("Not a bill. This purchase order has not been posted to the ledger."))
    buffer = io.BytesIO()
    SimpleDocTemplate(buffer, pagesize=letter, title=f"Purchase order {number}").build(story)
    return buffer.getvalue()
