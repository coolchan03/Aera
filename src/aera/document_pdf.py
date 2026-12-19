"""Printed invoice, bill and statement PDFs from saved receivable records.

Values are copied from the saved document and party records; nothing here computes tax or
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


def invoice_pdf(company_name, document, party, payments=()):
    """PDF bytes for one saved invoice or bill, its lines, totals and recorded payments."""
    colors, letter, getSampleStyleSheet, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle = _require()
    styles = getSampleStyleSheet()
    para = lambda text, style="BodyText": Paragraph(html.escape(str(text)).replace("\n", "<br/>"), styles[style])
    label = "Bill" if document.get("kind") == "AP" else "Invoice"
    number = document.get("number") or document.get("id", "")
    story = [para(company_name or "", "Heading2"), para(f"{label} {number}", "Title")]
    party_role = "Vendor" if document.get("kind") == "AP" else "Bill to"
    party_text = str(party.get("name", ""))
    if party.get("address"):
        party_text += "\n" + str(party["address"])
    meta = [["Field", "Value"],
            ["Date", document.get("posted_on", "")],
            ["Terms", document.get("terms") or "not set"],
            ["Due date", document.get("due_on") or "not set"],
            [party_role, party_text]]
    story.append(_table(meta, styles, Paragraph, Table, TableStyle, colors, align_last=False))
    story.append(Spacer(1, 12))
    lines = document.get("lines") or []
    if lines:
        rows = [["Description", "Amount"]] + [[line[0], _money(line[1])] for line in lines]
    else:
        rows = [["Description", "Amount"], [label, _money(document.get("total"))]]
    story.append(_table(rows, styles, Paragraph, Table, TableStyle, colors))
    story.append(Spacer(1, 12))
    total = Decimal(str(document.get("total", "0")))
    balance = Decimal(str(document.get("balance", document.get("total", "0"))))
    paid = total - balance
    totals = [["Summary", "Amount"]]
    try:
        tax_amount = Decimal(str(document.get("tax_amount", "0") or "0"))
    except (InvalidOperation, ValueError):
        tax_amount = Decimal("0")
    try:
        purchase_tax = Decimal(str(document.get("purchase_tax_amount", "0") or "0"))
    except (InvalidOperation, ValueError):
        purchase_tax = Decimal("0")
    if document.get("kind") == "AP" and purchase_tax > 0:
        subtotal_text = document.get("subtotal")
        subtotal = Decimal(str(subtotal_text)) if subtotal_text not in (None, "") else total - purchase_tax
        percent = str(document.get("purchase_tax_percent") or "").strip()
        source = str(document.get("purchase_tax_source") or "").strip()
        parts = []
        if percent:
            parts.append(f"{percent}%")
        if source:
            parts.append(f"source: {source}")
        tax_label = "Purchase tax (" + "; ".join(parts) + ")" if parts else "Purchase tax"
        totals.append(["Subtotal", _money(subtotal)])
        totals.append([tax_label, _money(purchase_tax)])
    elif tax_amount > 0:
        subtotal_text = document.get("subtotal")
        subtotal = Decimal(str(subtotal_text)) if subtotal_text not in (None, "") else total - tax_amount
        rate_name = str(document.get("tax_rate_name") or "").strip()
        rate_percent = str(document.get("tax_rate_percent") or "").strip()
        tax_label = "Sales tax"
        if rate_name and rate_percent:
            tax_label = f"Sales tax ({rate_name} {rate_percent}%)"
        elif rate_name:
            tax_label = f"Sales tax ({rate_name})"
        elif rate_percent:
            tax_label = f"Sales tax ({rate_percent}%)"
        totals.append(["Subtotal", _money(subtotal)])
        totals.append([tax_label, _money(tax_amount)])
    totals += [["Total", _money(total)],
               ["Paid", _money(paid)],
               ["Balance due", _money(balance)]]
    story.append(_table(totals, styles, Paragraph, Table, TableStyle, colors))
    if payments:
        story.append(Spacer(1, 12))
        paid_rows = [["Payment date", "Reference", "Amount"]]
        for payment in payments:
            if isinstance(payment, dict):
                paid_rows.append([payment.get("posted_on", ""), payment.get("payment_id", ""),
                                  _money(payment.get("amount"))])
            else:
                paid_rows.append([str(payment[0]), str(payment[1]), _money(payment[2])])
        story.append(_table(paid_rows, styles, Paragraph, Table, TableStyle, colors))
    buffer = io.BytesIO()
    SimpleDocTemplate(buffer, pagesize=letter, title=f"{label} {number}").build(story)
    return buffer.getvalue()


def statement_pdf(company_name, party, documents, as_of):
    """PDF bytes for one customer or vendor statement: open documents and their balances at as_of."""
    colors, letter, getSampleStyleSheet, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle = _require()
    styles = getSampleStyleSheet()
    para = lambda text, style="BodyText": Paragraph(html.escape(str(text)).replace("\n", "<br/>"), styles[style])
    party_text = str(party.get("name", ""))
    if party.get("address"):
        party_text += "\n" + str(party["address"])
    story = [para(company_name or "", "Heading2"), para("Statement", "Title"),
             para(f"As of {as_of}", "BodyText"), Spacer(1, 6),
             para(party_text, "BodyText"), Spacer(1, 12)]
    if documents:
        rows = [["Number", "Type", "Date", "Due date", "Total", "Balance"]]
        total = Decimal("0")
        balance = Decimal("0")
        for doc in documents:
            total += Decimal(str(doc.get("total", "0")))
            balance += Decimal(str(doc.get("balance", doc.get("total", "0"))))
            rows.append([doc.get("number") or doc.get("id", ""), doc.get("label") or doc.get("kind", ""),
                         doc.get("posted_on", ""), doc.get("due_on") or "", _money(doc.get("total")),
                         _money(doc.get("balance", doc.get("total")))])
        rows.append(["Total", "", "", "", _money(total), _money(balance)])
        story.append(_table(rows, styles, Paragraph, Table, TableStyle, colors))
    else:
        story.append(para("No invoices or bills on record.", "BodyText"))
    buffer = io.BytesIO()
    SimpleDocTemplate(buffer, pagesize=letter, title=f"Statement {party.get('name', '')}").build(story)
    return buffer.getvalue()
