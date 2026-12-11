"""M12.01: each export reconciles to a saved P&L snapshot.

Hand-computed fixture: sales 10.00 (4000), expense 4.00 (6000) in 2026.
Total operating income 10.00, net operating income 6.00, net income 6.00.
The snapshot records those figures with a digest; the CSV, XLSX, HTML and
PDF exports of the same saved parameters must show the same net income.
"""

import csv
import hashlib
import io
import json
import re
import shutil
import subprocess
from datetime import date
from decimal import Decimal

import pytest

from app.models.transactions import Transaction, TransactionLine

PARAMS = {"start_date": "2026-01-01", "end_date": "2026-12-31", "basis": "accrual", "hide_zero": False}
QS = "start_date=2026-01-01&end_date=2026-12-31&basis=accrual"


def _post(db_session, a, when, debit, credit, amount):
    t = Transaction(date=when, description="m12 snap", source_type="manual")
    db_session.add(t)
    db_session.flush()
    db_session.add(TransactionLine(transaction_id=t.id, account_id=debit, debit=Decimal(amount), credit=Decimal("0")))
    db_session.add(TransactionLine(transaction_id=t.id, account_id=credit, debit=Decimal("0"), credit=Decimal(amount)))
    db_session.commit()


def _net_income_from_csv(text):
    rows = list(csv.reader(io.StringIO(text.lstrip("\ufeff"))))
    for row in rows:
        if "Net Income" in row or "Net Operating Income" in row:
            return row[-1]
    raise AssertionError(rows)


def _net_income_from_xlsx(content, tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    path = tmp_path / "pl.xlsx"
    path.write_bytes(content)
    ws = openpyxl.load_workbook(path).active
    for row in ws.iter_rows(values_only=True):
        cells = [c for c in row if c is not None]
        if "Net Income" in cells or "Net Operating Income" in cells:
            return str(cells[-1])
    raise AssertionError("no net income row in xlsx")


def _net_income_from_html(text):
    for row in re.findall(r"<tr>(.*?)</tr>", text, flags=re.S):
        cells = re.findall(r"<t[hd]>(.*?)</t[hd]>", row, flags=re.S)
        if "Net Income" in cells or "Net Operating Income" in cells:
            return cells[-1]
    raise AssertionError("no net income row in html")


def _net_income_from_pdf(content, tmp_path):
    """pdftotext (raw) lists the labels, then the amounts column in row order;
    the report ends with Net Income, so its figure is the last amount."""
    if shutil.which("pdftotext") is None:
        pytest.skip("pdftotext is not installed")
    path = tmp_path / "pl.pdf"
    path.write_bytes(content)
    text = subprocess.run(["pdftotext", str(path), "-"], capture_output=True, text=True, check=True).stdout
    assert "Net Income" in text, text
    amounts = re.findall(r"\$(-?[\d,]+\.\d{2})", text)
    assert amounts, text
    return amounts[-1].replace(",", "")


def test_exports_reconcile_to_the_saved_snapshot(client, db_session, seed_accounts, tmp_path):
    a = seed_accounts
    _post(db_session, a, date(2026, 8, 1), a["1000"].id, a["4000"].id, "10")
    _post(db_session, a, date(2026, 8, 2), a["6000"].id, a["1000"].id, "4")

    saved = client.post("/api/saved-reports", json={"name": "Snap P&L", "report_type": "profit_loss", "parameters": PARAMS})
    assert saved.status_code == 201, saved.text
    sid = saved.json()["id"]

    snap = client.post(f"/api/saved-reports/{sid}/snapshots")
    assert snap.status_code == 201, snap.text
    body = snap.json()
    payload = body["payload"]
    assert payload == {
        "total_operating_income": "10.00", "total_cogs": "0.00",
        "net_operating_income": "6.00", "net_other_income": "0.00", "net_income": "6.00",
    }
    recomputed = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()
    assert body["digest"] == recomputed

    reread = client.get(f"/api/saved-reports/{sid}/snapshots/{body['id']}").json()
    assert reread["payload"] == payload and reread["digest"] == recomputed

    expected = payload["net_income"]
    assert Decimal(_net_income_from_csv(client.get(f"/api/reports/profit-loss/csv?{QS}").text)) == Decimal(expected)
    xlsx = client.get(f"/api/reports/profit-loss/xlsx?{QS}")
    assert xlsx.status_code == 200
    assert Decimal(_net_income_from_xlsx(xlsx.content, tmp_path)) == Decimal(expected)
    assert Decimal(_net_income_from_html(client.get(f"/api/reports/profit-loss/html?{QS}").text)) == Decimal(expected)
    pdf = client.get(f"/api/reports/profit-loss/pdf?{QS}")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    assert Decimal(_net_income_from_pdf(pdf.content, tmp_path)) == Decimal(expected)


def test_snapshot_refused_for_other_report_types(client):
    saved = client.post("/api/saved-reports", json={
        "name": "AR", "report_type": "ar_aging", "parameters": {"as_of_date": "2026-12-31"},
    })
    assert saved.status_code == 201, saved.text
    r = client.post(f"/api/saved-reports/{saved.json()['id']}/snapshots")
    assert r.status_code == 400
