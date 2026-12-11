"""M12.01 (Balance Sheet and Cash Flow): snapshots reconcile to the statements.

Hand-computed fixture: sales 10.00 received in cash (Dr 1000 / Cr 4000) and an
expense of 4.00 paid in cash (Dr 6000 / Cr 1000). Cash is 6.00, so:
- Balance Sheet 2026-12-31: total assets 6.00, liabilities 0.00, equity 6.00
  (the year's net income), balanced.
- Cash Flow 2026: net income 6.00, beginning cash 0.00, net change 6.00,
  ending cash 6.00.
The Balance Sheet exports (CSV, XLSX, PDF) must show total assets 6.00.
The Cash Flow has no export route in this app; its snapshot reconciles to
the on-screen statement only.
"""

import csv
import io
import re
import shutil
import subprocess
from datetime import date
from decimal import Decimal

import pytest

from app.models.transactions import Transaction, TransactionLine

BS_PARAMS = {"as_of_date": "2026-12-31", "basis": "accrual"}
CF_PARAMS = {"start_date": "2026-01-01", "end_date": "2026-12-31"}


def _post(db_session, a, when, dr, cr, amt):
    t = Transaction(date=when, description="m12 bs cf", source_type="manual")
    db_session.add(t)
    db_session.flush()
    db_session.add(TransactionLine(transaction_id=t.id, account_id=a[dr].id, debit=Decimal(amt), credit=Decimal("0")))
    db_session.add(TransactionLine(transaction_id=t.id, account_id=a[cr].id, debit=Decimal("0"), credit=Decimal(amt)))
    db_session.commit()


def _snapshot(client, body_type, params):
    saved = client.post("/api/saved-reports", json={"name": body_type, "report_type": body_type, "parameters": params})
    assert saved.status_code == 201, saved.text
    snap = client.post(f"/api/saved-reports/{saved.json()['id']}/snapshots")
    assert snap.status_code == 201, snap.text
    return snap.json()["payload"]


def _last_row_amount(rows_text_cells, label):
    for cells in rows_text_cells:
        if any(label.lower() == c.strip().lower() for c in cells):
            nums = [c for c in cells if re.search(r"\d", c)]
            return nums[-1].replace("$", "").replace(",", "") if nums else None
    return None


def test_balance_sheet_snapshot_and_exports(client, db_session, seed_accounts, tmp_path):
    a = seed_accounts
    _post(db_session, a, date(2026, 8, 1), "1000", "4000", "10")
    _post(db_session, a, date(2026, 8, 2), "6000", "1000", "4")

    payload = _snapshot(client, "balance_sheet", BS_PARAMS)
    assert payload == {"total_assets": "6.00", "total_liabilities": "0.00",
                       "total_equity": "6.00", "balanced": "true"}

    qs = "as_of_date=2026-12-31&basis=accrual"
    rows = list(csv.reader(io.StringIO(client.get(f"/api/reports/balance-sheet/csv?{qs}").text.lstrip("\ufeff"))))
    assert Decimal(_last_row_amount(rows, "Total Assets")) == Decimal("6.00")

    xlsx = client.get(f"/api/reports/balance-sheet/xlsx?{qs}")
    assert xlsx.status_code == 200
    openpyxl = pytest.importorskip("openpyxl")
    path = tmp_path / "bs.xlsx"
    path.write_bytes(xlsx.content)
    xrows = [[c for c in r if c is not None] for r in openpyxl.load_workbook(path).active.iter_rows(values_only=True)]
    xrows = [[str(c) for c in r] for r in xrows]
    assert Decimal(_last_row_amount(xrows, "Total Assets")) == Decimal("6.00")

    pdf = client.get(f"/api/reports/balance-sheet/pdf?{qs}")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    if shutil.which("pdftotext") is None:
        pytest.skip("pdftotext is not installed")
    ppath = tmp_path / "bs.pdf"
    ppath.write_bytes(pdf.content)
    text = subprocess.run(["pdftotext", str(ppath), "-"], capture_output=True, text=True, check=True).stdout
    assert "Total Assets" in text and "6.00" in text


def test_cash_flow_snapshot_matches_the_statement(client, db_session, seed_accounts):
    a = seed_accounts
    _post(db_session, a, date(2026, 8, 1), "1000", "4000", "10")
    _post(db_session, a, date(2026, 8, 2), "6000", "1000", "4")

    payload = _snapshot(client, "cash_flow", CF_PARAMS)
    assert payload == {"net_income": "6.00", "net_change": "6.00",
                       "beginning_cash": "0.00", "ending_cash": "6.00"}

    screen = client.get("/api/reports/cash-flow?start_date=2026-01-01&end_date=2026-12-31").json()
    assert round(screen["net_income"], 2) == 6.0
    assert round(screen["net_change"], 2) == 6.0
    assert round(screen["ending_cash"], 2) == 6.0


def test_unsupported_type_still_refused(client):
    saved = client.post("/api/saved-reports", json={"name": "AR", "report_type": "ar_aging", "parameters": {"as_of_date": "2026-12-31"}})
    assert client.post(f"/api/saved-reports/{saved.json()['id']}/snapshots").status_code == 400
