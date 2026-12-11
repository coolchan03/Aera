"""M12.03 (cover and notes): a statements pack opens with its saved cover page,
carries its footnote, and reproduces identically from the same template.

Hand-computed fixture: sales 10.00 and expense 4.00, so net income 6.00.
"""

import shutil
import subprocess
from datetime import date
from decimal import Decimal

import pytest

from app.models.transactions import Transaction, TransactionLine

COVER_TITLE = "Aera Synthetic Co - FY2026 Statements"
COVER_TEXT = "Cover text: synthetic company, unaudited."
NOTE = "Footnote: figures are unaudited."


def _pdf_bytes(client, url):
    r = client.get(url)
    assert r.status_code == 200 and r.content[:4] == b"%PDF", r.text[:200]
    return r.content


def _text(content, tmp_path, name, first=None, last=None):
    path = tmp_path / name
    path.write_bytes(content)
    args = ["pdftotext"]
    if first:
        args += ["-f", str(first), "-l", str(last or first)]
    return subprocess.run(args + [str(path), "-"], capture_output=True, text=True, check=True).stdout


def test_cover_and_notes_reproduce_identically(client, db_session, seed_accounts, tmp_path):
    pytest.importorskip("weasyprint")
    if shutil.which("pdftotext") is None:
        pytest.skip("pdftotext is not installed")
    a = seed_accounts
    for when, dr, cr, amt in ((date(2026, 9, 1), "1000", "4000", "10"), (date(2026, 9, 2), "6000", "1000", "4")):
        t = Transaction(date=when, description="m12 cover", source_type="manual")
        db_session.add(t)
        db_session.flush()
        db_session.add(TransactionLine(transaction_id=t.id, account_id=a[dr].id, debit=Decimal(amt), credit=Decimal("0")))
        db_session.add(TransactionLine(transaction_id=t.id, account_id=a[cr].id, debit=Decimal("0"), credit=Decimal(amt)))
    db_session.commit()

    tpl = client.post("/api/saved-reports", json={
        "name": "Cover pack", "report_type": "financial_statements",
        "parameters": {"notes": NOTE, "cover_title": COVER_TITLE, "cover_text": COVER_TEXT},
    })
    assert tpl.status_code == 201, tpl.text
    url = f"/api/reports/financial-statements/pdf?start_date=2026-01-01&end_date=2026-12-31&template_id={tpl.json()['id']}"

    one = _pdf_bytes(client, url)
    two = _pdf_bytes(client, url)
    first_page = _text(one, tmp_path, "cover.pdf", first=1)
    assert COVER_TITLE in first_page and COVER_TEXT in first_page
    whole = _text(one, tmp_path, "whole.pdf")
    assert NOTE in whole
    assert "Net Income" in whole and "$6.00" in whole
    assert _text(one, tmp_path, "a.pdf") == _text(two, tmp_path, "b.pdf")


def test_overlong_cover_title_refused(client):
    r = client.post("/api/saved-reports", json={
        "name": "Bad cover", "report_type": "financial_statements",
        "parameters": {"cover_title": "x" * 201},
    })
    assert r.status_code == 400
