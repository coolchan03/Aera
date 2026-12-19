"""Printed donation receipts and year-end giving statements from saved donor and gift records.

Values are copied from the saved records; nothing here computes tax or changes any record.
Text is escaped, so markup is shown literally. Missing reportlab raises ExportDependencyError
through the shared export check.
"""
import html
import io
from decimal import Decimal, InvalidOperation

from aera.export import ExportDependencyError

RECEIPT_SENTENCE = "No goods or services were provided in exchange for this contribution."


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


def _donor_text(donor):
    text = str(donor.get("name", ""))
    if donor.get("address"):
        text += "\n" + str(donor["address"])
    return text


def receipt_pdf(org_name, donor, gift):
    """PDF bytes for one gift receipt with its receipt number, amount and the standard sentence."""
    colors, letter, getSampleStyleSheet, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle = _require()
    styles = getSampleStyleSheet()
    para = lambda text, style="BodyText": Paragraph(html.escape(str(text)).replace("\n", "<br/>"), styles[style])
    receipt_number = gift.get("receipt_number", "")
    story = [para(org_name or "", "Heading2"), para("Donation receipt", "Title"),
             para(f"Receipt number: {receipt_number}", "BodyText"), Spacer(1, 6),
             para(_donor_text(donor), "BodyText"), Spacer(1, 12)]
    details = [["Field", "Value"],
               ["Gift date", gift.get("date", "")],
               ["Amount", _money(gift.get("amount"))],
               ["Fund", gift.get("fund", "")],
               ["Restriction", gift.get("restriction", "")],
               ["Method", gift.get("method", "")]]
    if gift.get("note"):
        details.append(["Note", gift.get("note", "")])
    story.append(_table(details, styles, Paragraph, Table, TableStyle, colors, align_last=False))
    story.append(Spacer(1, 12))
    story.append(para(RECEIPT_SENTENCE, "BodyText"))
    buffer = io.BytesIO()
    SimpleDocTemplate(buffer, pagesize=letter, title=f"Donation receipt {receipt_number}").build(story)
    return buffer.getvalue()


def statement_pdf(org_name, donor, gifts, year):
    """PDF bytes for one donor's year-end giving statement: every gift for the year and the total."""
    colors, letter, getSampleStyleSheet, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle = _require()
    styles = getSampleStyleSheet()
    para = lambda text, style="BodyText": Paragraph(html.escape(str(text)).replace("\n", "<br/>"), styles[style])
    story = [para(org_name or "", "Heading2"), para(f"Giving statement {year}", "Title"), Spacer(1, 6),
             para(_donor_text(donor), "BodyText"), Spacer(1, 12)]
    rows = [["Date", "Receipt", "Fund", "Restriction", "Amount"]]
    total = Decimal("0")
    for gift in gifts:
        total += Decimal(str(gift.get("amount", "0")))
        rows.append([gift.get("date", ""), gift.get("receipt_number", ""), gift.get("fund", ""),
                     gift.get("restriction", ""), _money(gift.get("amount"))])
    if len(rows) == 1:
        story.append(para("No gifts recorded for this year.", "BodyText"))
    else:
        rows.append(["Total", "", "", "", _money(total)])
        story.append(_table(rows, styles, Paragraph, Table, TableStyle, colors))
    buffer = io.BytesIO()
    SimpleDocTemplate(buffer, pagesize=letter, title=f"Giving statement {year} {donor.get('name', '')}").build(story)
    return buffer.getvalue()
