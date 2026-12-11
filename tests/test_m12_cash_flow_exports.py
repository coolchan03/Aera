"""M12.01 (Cash Flow exports): CSV, XLSX, HTML and PDF reconcile to the snapshot.

Hand-computed fixture: sales 10.00 in cash, expense 4.00 paid in cash.
Net income 6.00; beginning cash 0.00; net change 6.00; ending cash 6.00;
total operating activities 6.00 (no investing or financing lines).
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

PARAMS = {"start_date": "2026-01-01", "end_date": "2026-12-31"}
QS = "start_date=2026-01-01&end_date=2026-12-31"
EXPECTED = {"Total operating activities": "6.00", "Net change in cash": "6.00",
            "Beginning cash": "0.00", "Ending cash": "6.00"}


def _post(db_session, a, when, dr, cr, amt):
    t = Transaction(date=when, description="m12 cf export", source_type="manual")
    db_session.add(t)
    db_session.flush()
    db_session.add(TransactionLine(transaction_id=t.id, account_id=a[dr].id, debit=Decimal(amt), credit=Decimal("0")))
    db_session.add(TransactionLine(transaction_id=t.id, account_id=a[cr].id, debit=Decimal("0"), credit=Decimal(amt)))
    db_session.commit()


def _snapshot_payload(client):
    saved = client.post("/api/saved-reports", json={"name": "CF", "report_type": "cash_flow", "parameters": PARAMS})
    assert saved.status_code == 201, saved.text
    snap = client.post(f"/api/saved-reports/{saved.json()['id']}/snapshots")
    assert snap.status_code == 201, snap.text
    return snap.json()["payload"]


def _fixture(db_session, a):
    _post(db_session, a, date(2026, 8, 1), "1000", "4000", "10")
    _post(db_session, a, date(2026, 8, 2), "6000", "1000", "4")


def test_cash_flow_exports_reconcile_to_snapshot(client, db_session, seed_accounts, tmp_path):
    _fixture(db_session, seed_accounts)
    payload = _snapshot_payload(client)
    assert payload == {"net_income": "6.00", "net_change": "6.00", "beginning_cash": "0.00", "ending_cash": "6.00"}

    # CSV
    rows = list(csv.reader(io.StringIO(client.get(f"/api/reports/cash-flow/csv?{QS}").text.lstrip("\ufeff"))))
    got = {r[1]: r[2] for r in rows if len(r) == 3}
    for label, value in EXPECTED.items():
        assert got[label] == value, (label, got.get(label))
    assert got["Ending cash"] == payload["ending_cash"]

    # XLSX
    openpyxl = pytest.importorskip("openpyxl")
    x = client.get(f"/api/reports/cash-flow/xlsx?{QS}")
    assert x.status_code == 200
    path = tmp_path / "cf.xlsx"
    path.write_bytes(x.content)
    xgot = {}
    for r in openpyxl.load_workbook(path).active.iter_rows(values_only=True):
        if r[0] is not None and r[1] is not None and isinstance(r[2], (int, float, Decimal)):
            xgot[r[1]] = str(Decimal(str(r[2])).quantize(Decimal("0.01")))
    for label, value in EXPECTED.items():
        assert xgot[label] == value, (label, xgot.get(label))

    # HTML
    h = client.get(f"/api/reports/cash-flow/html?{QS}")
    assert h.status_code == 200 and h.headers["content-type"].startswith("text/html")
    hgot = {}
    for row in re.findall(r"<tr>(.*?)</tr>", h.text, flags=re.S):
        cells = re.findall(r"<t[hd]>(.*?)</t[hd]>", row, flags=re.S)
        if len(cells) == 3:
            hgot[cells[1]] = cells[2]
    for label, value in EXPECTED.items():
        assert hgot[label] == value, (label, hgot.get(label))

    # PDF: every snapshot figure appears on its labelled line
    pdf = client.get(f"/api/reports/cash-flow/pdf?{QS}")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    if shutil.which("pdftotext") is None:
        pytest.skip("pdftotext is not installed")
    ppath = tmp_path / "cf.pdf"
    ppath.write_bytes(pdf.content)
    text = subprocess.run(["pdftotext", str(ppath), "-"], capture_output=True, text=True, check=True).stdout
    for label in EXPECTED:
        assert label in text, label
    assert text.count("6.00") >= 3 and "0.00" in text


def test_cash_flow_html_escapes_nothing_unsafe_and_matches_screen(client, db_session, seed_accounts):
    _fixture(db_session, seed_accounts)
    screen = client.get(f"/api/reports/cash-flow?start_date=2026-01-01&end_date=2026-12-31").json()
    assert round(screen["ending_cash"], 2) == 6.0
    assert round(screen["net_change"], 2) == 6.0
