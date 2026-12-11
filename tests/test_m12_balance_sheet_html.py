"""M12.01 (Balance Sheet HTML): the page matches the CSV cell for cell and the
snapshot's figures.

Hand-computed fixture as in test_m12_snapshot_bs_cf: total assets 6.00,
total liabilities 0.00, total equity 6.00. Markup in an account name is escaped.
"""

import csv
import io
import re
from datetime import date
from decimal import Decimal

from app.models.transactions import Transaction, TransactionLine

NAME = '<b>Cash & "Bank"</b>'
QS = "as_of_date=2026-12-31&basis=accrual"


def _post(db_session, a, when, dr, cr, amt):
    t = Transaction(date=when, description="m12 bs html", source_type="manual")
    db_session.add(t)
    db_session.flush()
    db_session.add(TransactionLine(transaction_id=t.id, account_id=dr.id, debit=Decimal(amt), credit=Decimal("0")))
    db_session.add(TransactionLine(transaction_id=t.id, account_id=cr.id, debit=Decimal("0"), credit=Decimal(amt)))
    db_session.commit()


def _html_rows(text):
    import html as h
    out = []
    for row in re.findall(r"<tr>(.*?)</tr>", text, flags=re.S):
        out.append([h.unescape(c) for c in re.findall(r"<t[hd]>(.*?)</t[hd]>", row, flags=re.S)])
    return out


def test_balance_sheet_html_matches_csv_and_snapshot(client, db_session, seed_accounts):
    a = seed_accounts
    a["1000"].name = NAME
    db_session.commit()
    _post(db_session, a, date(2026, 8, 1), a["1000"], a["4000"], "10")
    _post(db_session, a, date(2026, 8, 2), a["6000"], a["1000"], "4")

    saved = client.post("/api/saved-reports", json={
        "name": "BS html", "report_type": "balance_sheet",
        "parameters": {"as_of_date": "2026-12-31", "basis": "accrual"},
    })
    snap = client.post(f"/api/saved-reports/{saved.json()['id']}/snapshots").json()["payload"]
    assert snap == {"total_assets": "6.00", "total_liabilities": "0.00", "total_equity": "6.00", "balanced": "true"}

    csv_rows = [r for r in csv.reader(io.StringIO(client.get(f"/api/reports/balance-sheet/csv?{QS}").text.lstrip("\ufeff"))) if any(c != "" for c in r)]
    r = client.get(f"/api/reports/balance-sheet/html?{QS}")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    assert "<b>" not in r.text and "&lt;b&gt;" in r.text

    rows = _html_rows(r.text)
    assert rows == [[c.lstrip("\ufeff") for c in row] for row in csv_rows]
    assert any(NAME in c for row in rows for c in row)
    def after(label):
        row = next(row for row in rows if label in row)
        return row[row.index(label) + 1]

    assert after("Total Assets") == "6.00" == snap["total_assets"]
    assert after("Total Equity") == "6.00" == snap["total_equity"]
