"""M12.03: the accountants' package reproduces with the saved template's cover
and notes, and its statements pack opens with the cover page.

Fixture as in test_m12_cover_page: net income 6.00. Two calls with the same
template give the same entry names and the same statements text.
"""

import io
import shutil
import subprocess
import zipfile
from datetime import date
from decimal import Decimal

import pytest

from app.models.transactions import Transaction, TransactionLine

COVER_TITLE = "Aera Package Cover"
NOTE = "Package footnote: unaudited."


def _text(content, tmp_path, name, first=None):
    path = tmp_path / name
    path.write_bytes(content)
    args = ["pdftotext"] + (["-f", str(first), "-l", str(first)] if first else [])
    return subprocess.run(args + [str(path), "-"], capture_output=True, text=True, check=True).stdout


def test_package_with_template_reproduces_cover_and_notes(client, db_session, seed_accounts, tmp_path):
    pytest.importorskip("weasyprint")
    if shutil.which("pdftotext") is None:
        pytest.skip("pdftotext is not installed")
    a = seed_accounts
    for when, dr, cr, amt in ((date(2026, 9, 1), "1000", "4000", "10"), (date(2026, 9, 2), "6000", "1000", "4")):
        t = Transaction(date=when, description="m12 package", source_type="manual")
        db_session.add(t)
        db_session.flush()
        db_session.add(TransactionLine(transaction_id=t.id, account_id=a[dr].id, debit=Decimal(amt), credit=Decimal("0")))
        db_session.add(TransactionLine(transaction_id=t.id, account_id=a[cr].id, debit=Decimal("0"), credit=Decimal(amt)))
    db_session.commit()

    tpl = client.post("/api/saved-reports", json={
        "name": "Package pack", "report_type": "financial_statements",
        "parameters": {"notes": NOTE, "cover_title": COVER_TITLE},
    })
    assert tpl.status_code == 201, tpl.text
    url = (f"/api/reports/accountants-package?start_date=2026-01-01&end_date=2026-12-31"
           f"&template_id={tpl.json()['id']}")

    def read(url):
        r = client.get(url)
        assert r.status_code == 200, r.text[:200]
        z = zipfile.ZipFile(io.BytesIO(r.content))
        return {n: z.read(n) for n in z.namelist()}

    one, two = read(url), read(url)
    assert sorted(one) == sorted(two)
    stmt = next(n for n in one if n.startswith("financial-statements_") and n.endswith(".pdf"))
    assert _text(one[stmt], tmp_path, "pack.pdf", first=1).strip().startswith(COVER_TITLE)
    assert NOTE in _text(one[stmt], tmp_path, "pack2.pdf")
    assert "$6.00" in _text(one[stmt], tmp_path, "pack3.pdf")
    assert _text(one[stmt], tmp_path, "p1.pdf") == _text(two[stmt], tmp_path, "p2.pdf")


def test_package_refuses_a_non_statement_template(client):
    saved = client.post("/api/saved-reports", json={
        "name": "AR", "report_type": "ar_aging", "parameters": {"as_of_date": "2026-12-31"},
    })
    r = client.get(f"/api/reports/accountants-package?start_date=2026-01-01&end_date=2026-12-31&template_id={saved.json()['id']}")
    assert r.status_code == 400
