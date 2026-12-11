# ============================================================================
# Cash Flow exports (M12.01): one table of the statement's lines and totals,
# written as CSV, HTML, XLSX and as PDF sections. Every format reads the same
# rows, so each export reconciles to the on-screen statement and its snapshot.
# ============================================================================

from __future__ import annotations

import csv
import html
import io
from decimal import Decimal


def _cents(value) -> str:
    return str(Decimal(str(value or 0)).quantize(Decimal("0.01")))


def cash_flow_table(data: dict) -> list[tuple[str, str, str]]:
    """(section, line, amount) for each line, then each total, in the order
    the statement prints them. Amounts are cent strings."""
    rows: list[tuple[str, str, str]] = []
    for r in data["operating"]:
        rows.append(("Operating", r["account_name"], _cents(r["amount"])))
    rows.append(("Operating", "Total operating activities", _cents(data["total_operating"])))
    for r in data["investing"]:
        rows.append(("Investing", r["account_name"], _cents(r["amount"])))
    rows.append(("Investing", "Total investing activities", _cents(data["total_investing"])))
    for r in data["financing"]:
        rows.append(("Financing", r["account_name"], _cents(r["amount"])))
    rows.append(("Financing", "Total financing activities", _cents(data["total_financing"])))
    rows.append(("Summary", "Net change in cash", _cents(data["net_change"])))
    rows.append(("Summary", "Beginning cash", _cents(data["beginning_cash"])))
    rows.append(("Summary", "Ending cash", _cents(data["ending_cash"])))
    return rows


def cash_flow_csv(data: dict, company: str) -> str:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Company", company])
    w.writerow(["Report", "Statement of Cash Flows"])
    w.writerow(["Period", f"{data['start_date']} to {data['end_date']}"])
    w.writerow([])
    w.writerow(["Section", "Line", "Amount"])
    for section, label, amount in cash_flow_table(data):
        w.writerow([section, label, amount])
    return out.getvalue()


def csv_text_to_html(text: str, title: str) -> str:
    """The rows of a CSV export as an HTML table, every cell escaped."""
    rows = [r for r in csv.reader(io.StringIO(text.lstrip("\ufeff"))) if any(c != "" for c in r)]
    body = []
    for i, row in enumerate(rows):
        tag = "th" if i == 0 else "td"
        body.append("<tr>" + "".join(f"<{tag}>{html.escape(c, quote=True)}</{tag}>" for c in row) + "</tr>")
    t = html.escape(title, quote=True)
    return (
        '<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
        f"<title>{t}</title></head><body>\n<h1>{t}</h1>\n<table>\n"
        + "\n".join(body)
        + "\n</table>\n</body></html>\n"
    )


def cash_flow_xlsx(data: dict, company: str) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Cash Flow"
    ws.append(["Company", company])
    ws.append(["Report", "Statement of Cash Flows"])
    ws.append(["Period", f"{data['start_date']} to {data['end_date']}"])
    ws.append([])
    ws.append(["Section", "Line", "Amount"])
    for section, label, amount in cash_flow_table(data):
        ws.append([section, label, Decimal(amount)])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def cash_flow_pdf_section(data: dict) -> dict:
    return {
        "title": "Statement of Cash Flows",
        "period": f"{data['start_date']} – {data['end_date']}",
        "columns": ["Section", "Line", "Amount"],
        "rows": [{"cells": [s, l, a]} for s, l, a in cash_flow_table(data)],
    }
