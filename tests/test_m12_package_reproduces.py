"""M12.03 (partial): the statements pack reproduces from the same inputs, with its saved notes.

Run twice with the same template and period, the PDF text is identical and carries
the footnote from the saved template. The cover and the package zip are not covered.
"""

import shutil
import subprocess
from datetime import date
from decimal import Decimal

import pytest

from app.models.transactions import Transaction, TransactionLine

NOTE = "Footnote: figures are unaudited."


def _pdf_text(client, url, tmp_path, name):
    r = client.get(url)
    assert r.status_code == 200 and r.content[:4] == b"%PDF", r.text[:200]
    path = tmp_path / name
    path.write_bytes(r.content)
    return subprocess.run(["pdftotext", str(path), "-"], capture_output=True, text=True, check=True).stdout


def test_statements_pack_reproduces_with_notes(client, db_session, seed_accounts, tmp_path):
    pytest.importorskip("weasyprint")
    if shutil.which("pdftotext") is None:
        pytest.skip("pdftotext is not installed")
    a = seed_accounts
    t = Transaction(date=date(2026, 9, 1), description="sale", source_type="manual")
    db_session.add(t)
    db_session.flush()
    db_session.add(TransactionLine(transaction_id=t.id, account_id=a["1000"].id, debit=Decimal("75"), credit=Decimal("0")))
    db_session.add(TransactionLine(transaction_id=t.id, account_id=a["4000"].id, debit=Decimal("0"), credit=Decimal("75")))
    db_session.commit()

    tpl = client.post("/api/saved-reports", json={
        "name": "Pack notes", "report_type": "financial_statements", "parameters": {"notes": NOTE},
    })
    assert tpl.status_code == 201, tpl.text
    url = f"/api/reports/financial-statements/pdf?start_date=2026-01-01&end_date=2026-12-31&template_id={tpl.json()['id']}"

    first = _pdf_text(client, url, tmp_path, "one.pdf")
    second = _pdf_text(client, url, tmp_path, "two.pdf")
    assert NOTE in first
    assert first == second
