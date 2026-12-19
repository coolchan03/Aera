"""Overdue invoice reminders: list past-due customer invoices, a reminder letter PDF, and email.

Overdue rows come from saved invoice balances (aera.party_book); this module never changes a
record, adds no fee or interest, and posts nothing. Email goes through aera.email_send.
"""
import html
import io
from datetime import date
from decimal import Decimal, InvalidOperation

from aera import email_send, party_book
from aera.email_send import EmailError
from aera.export import ExportDependencyError
from aera.storage import CompanyStore


class CollectionsError(ValueError):
    """Refused with a reason. Nothing was sent or written when this is raised."""


def _day(value, label="As-of date"):
    if not isinstance(value, str):
        raise CollectionsError(f"{label} must be an ISO date (YYYY-MM-DD).")
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        raise CollectionsError(f"{label} must be an ISO date (YYYY-MM-DD).") from None


def _money(value):
    try:
        return f"{Decimal(str(value)):.2f}"
    except (InvalidOperation, ValueError):
        return str(value if value is not None else "")


def overdue_invoices(store, as_of, min_days=1):
    """Saved customer invoices with a positive balance at least min_days past due on as_of.

    The due date is the invoice due date when set, else its invoice date. Rows are sorted by due
    date, then number. Money values are exact Decimals; nothing is rounded or changed here.
    """
    if type(min_days) is not int or isinstance(min_days, bool) or min_days < 1:
        raise CollectionsError("min_days must be a whole number of at least 1.")
    day = _day(as_of)
    parties = {p["id"]: p for p in party_book.list_parties(store)}
    rows = []
    for doc in party_book.list_documents(store, "AR"):
        try:
            balance = Decimal(str(doc["balance"]))
        except (InvalidOperation, KeyError):
            raise CollectionsError(f"Invoice {doc.get('number') or doc.get('id')} has an invalid balance.") from None
        if balance <= 0:
            continue
        effective = doc.get("due_on") or doc.get("posted_on") or ""
        due = _day(effective, "Invoice due date")
        days = (day - due).days
        if days < min_days:
            continue
        party = parties.get(doc["party_id"], {})
        rows.append({
            "doc_id": doc["id"], "number": doc.get("number") or doc["id"], "party_id": doc["party_id"],
            "party_name": party.get("name", ""), "party_email": party.get("email", ""),
            "posted_on": doc.get("posted_on", ""), "due_on": due.isoformat(), "days_overdue": days,
            "total": Decimal(str(doc["total"])), "balance": balance,
        })
    rows.sort(key=lambda r: (r["due_on"], r["number"]))
    return rows


def by_party(rows):
    """Group overdue rows by customer in first-seen order (rows are normally oldest due first).

    Returns a list of dicts: party_id, party_name, party_email, rows, total_balance.
    """
    groups = {}
    order = []
    for row in rows:
        party_id = row["party_id"]
        if party_id not in groups:
            groups[party_id] = {"party_id": party_id, "party_name": row["party_name"],
                                "party_email": row["party_email"], "rows": [], "total_balance": Decimal("0")}
            order.append(party_id)
        groups[party_id]["rows"].append(row)
        groups[party_id]["total_balance"] += row["balance"]
    return [groups[party_id] for party_id in order]


def _require():
    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import letter
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    except ImportError as error:
        raise ExportDependencyError("reportlab is required for PDF export") from error
    return colors, letter, getSampleStyleSheet, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def _table(rows, styles, Paragraph, Table, TableStyle, colors):
    cell = lambda value: Paragraph(html.escape(str(value)), styles["BodyText"])
    table = Table([[cell(v) for v in row] for row in rows], repeatRows=1)
    table.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
        ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
        ("ALIGN", (-1, 0), (-1, -1), "RIGHT"),
    ]))
    return table


def reminder_pdf(company_name, party, rows, as_of):
    """PDF bytes for one past-due reminder letter listing the customer's overdue invoices."""
    if not rows:
        raise CollectionsError("No overdue invoices to put in a reminder. Nothing was written.")
    _day(as_of)
    colors, letter, getSampleStyleSheet, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle = _require()
    styles = getSampleStyleSheet()

    def para(text, style="BodyText"):
        return Paragraph(html.escape(str(text)).replace("\n", "<br/>"), styles[style])

    party_name = str(party.get("name", "") or "")
    party_text = party_name
    if party.get("address"):
        party_text += "\n" + str(party["address"])
    story = [para(company_name or "", "Heading2"), para("Past due reminder", "Title"),
             para(f"Date: {as_of}"), Spacer(1, 6), para(party_text), Spacer(1, 12),
             para(f"Our records show that the following invoice(s) are past due as of {as_of}. "
                  "Please contact us if you have already paid or have a question about this account."),
             Spacer(1, 12)]
    table_rows = [["Invoice", "Invoice date", "Due date", "Days overdue", "Balance"]]
    total = Decimal("0")
    for row in rows:
        total += Decimal(str(row["balance"]))
        table_rows.append([row["number"], row.get("posted_on", ""), row.get("due_on", ""),
                           str(row["days_overdue"]), _money(row["balance"])])
    table_rows.append(["Total due", "", "", "", _money(total)])
    story.append(_table(table_rows, styles, Paragraph, Table, TableStyle, colors))
    story.append(Spacer(1, 12))
    story.append(para("Thank you."))
    buffer = io.BytesIO()
    SimpleDocTemplate(buffer, pagesize=letter, title=f"Past due reminder {party_name}").build(story)
    return buffer.getvalue()


def _company_name(store):
    try:
        return CompanyStore(store.path).read().metadata.get("name", "") or ""
    except Exception:
        return ""


def reminder_email(config_folder, store, party_id, as_of=None, company_name=None, *, transport=None,
                   environ=None):
    """Email one customer their past-due reminder PDF. Returns the send result dict."""
    if config_folder is None:
        raise CollectionsError("Email settings folder is not available. Nothing was sent.")
    day = as_of or date.today().isoformat()
    _day(day)
    party = next((p for p in party_book.list_parties(store) if p["id"] == party_id), None)
    if party is None:
        raise CollectionsError("The customer record was not found. Nothing was sent.")
    rows = [row for row in overdue_invoices(store, day) if row["party_id"] == party_id]
    if not rows:
        raise CollectionsError(f"No overdue invoices for {party['name']} as of {day}. Nothing was sent.")
    email = str(party.get("email", "") or "").strip()
    if not email:
        raise CollectionsError("Add an email address on the customer record first. Nothing was sent.")
    name = _company_name(store) if company_name is None else company_name
    subject = f"Past due invoices from {name or 'Aera'}"
    total = sum((row["balance"] for row in rows), Decimal("0"))
    body = "\n".join([
        f"Hello {party['name']},",
        "",
        f"Our records show that {len(rows)} invoice(s) are past due as of {day}, with a total of "
        f"{_money(total)} still open. The list is attached.",
        "Please contact us if you have already paid or have a question about this account.",
        "",
        name or "Aera",
    ]) + "\n"
    pdf = reminder_pdf(name, party, rows, day)
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in party["name"]).strip("-") or "customer"
    try:
        settings = email_send.load_email_settings(config_folder)
        return email_send.send_email(config_folder, settings, to=email, subject=subject, body=body,
                                     attachments=[(f"reminder-{safe}.pdf", pdf)], transport=transport,
                                     environ=environ)
    except EmailError as error:
        raise CollectionsError(str(error)) from None
