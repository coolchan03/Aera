"""M12.01 (partial): the P&L CSV and XLSX exports reconcile to the on-screen net income.

No HTML export exists for the P&L, so HTML is not covered; PDF is checked when
pdftotext is installed.
"""

import io
import shutil
import subprocess
from datetime import date
from decimal import Decimal

import pytest

from app.models.transactions import Transaction, TransactionLine

PERIOD = "start_date=2026-01-01&end_date=2026-12-31"


def _sale(db_session, a, amount):
    t = Transaction(date=date(2026, 7, 1), description="sale", source_type="manual")
    db_session.add(t)
    db_session.flush()
    db_session.add(TransactionLine(transaction_id=t.id, account_id=a["1000"].id, debit=Decimal(amount), credit=Decimal("0")))
    db_session.add(TransactionLine(transaction_id=t.id, account_id=a["4000"].id, debit=Decimal("0"), credit=Decimal(amount)))
    db_session.commit()


def test_csv_export_carries_the_screen_net_income(client, db_session, seed_accounts):
    _sale(db_session, seed_accounts, "1234.56")
    screen = client.get(f"/api/reports/profit-loss?{PERIOD}").json()["net_operating_income"]
    assert screen == 1234.56
    r = client.get(f"/api/reports/profit-loss/csv?{PERIOD}")
    assert r.status_code == 200
    assert "1234.56" in r.text


def test_xlsx_export_carries_the_screen_net_income(client, db_session, seed_accounts):
    openpyxl = pytest.importorskip("openpyxl")
    _sale(db_session, seed_accounts, "1234.56")
    r = client.get(f"/api/reports/profit-loss/xlsx?{PERIOD}")
    assert r.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(r.content), data_only=True)
    values = [c for ws in wb.worksheets for row in ws.iter_rows(values_only=True) for c in row]
    assert any(isinstance(v, (int, float)) and abs(v - 1234.56) < 0.005 for v in values)


def test_pdf_export_carries_the_screen_net_income(client, db_session, seed_accounts, tmp_path):
    pytest.importorskip("weasyprint")
    if shutil.which("pdftotext") is None:
        pytest.skip("pdftotext is not installed")
    _sale(db_session, seed_accounts, "1234.56")
    r = client.get(f"/api/reports/profit-loss/pdf?{PERIOD}")
    assert r.status_code == 200 and r.content[:4] == b"%PDF"
    path = tmp_path / "pl.pdf"
    path.write_bytes(r.content)
    text = subprocess.run(["pdftotext", str(path), "-"], capture_output=True, text=True, check=True).stdout
    assert "1,234.56" in text or "1234.56" in text
