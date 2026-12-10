"""M12.01/M12.02 (HTML part): the P&L HTML export reconciles to the CSV and
the screen, and escapes names that contain markup.

Expected values are set by hand: sales 10.00 on account 4000 named with
markup characters, expense 4.00 on account 6000. Net operating income 6.00.
"""

import csv
import html as html_lib
import io
import re
from datetime import date
from decimal import Decimal

from app.models.transactions import Transaction, TransactionLine

NAME = '<script>alert("x") & "Sales"</script>'
PERIOD = "start_date=2026-01-01&end_date=2026-12-31"


def _post(db_session, a, when, debit_id, credit_id, amount):
    t = Transaction(date=when, description="m12", source_type="manual")
    db_session.add(t)
    db_session.flush()
    db_session.add(TransactionLine(transaction_id=t.id, account_id=debit_id, debit=Decimal(amount), credit=Decimal("0")))
    db_session.add(TransactionLine(transaction_id=t.id, account_id=credit_id, debit=Decimal("0"), credit=Decimal(amount)))
    db_session.commit()


def _html_cells(text):
    rows = re.findall(r"<tr>(.*?)</tr>", text, flags=re.S)
    out = []
    for r in rows:
        out.append([html_lib.unescape(c) for c in re.findall(r"<t[hd]>(.*?)</t[hd]>", r, flags=re.S)])
    return out


def test_html_export_matches_csv_and_screen_and_escapes_markup(client, db_session, seed_accounts):
    a = seed_accounts
    a["4000"].name = NAME
    db_session.commit()
    _post(db_session, a, date(2026, 8, 1), a["1000"].id, a["4000"].id, "10")
    _post(db_session, a, date(2026, 8, 2), a["6000"].id, a["1000"].id, "4")

    screen = client.get(f"/api/reports/profit-loss?{PERIOD}").json()
    assert round(screen["net_operating_income"], 2) == 6.0

    csv_rows = list(csv.reader(io.StringIO(client.get(f"/api/reports/profit-loss/csv?{PERIOD}").text)))
    r = client.get(f"/api/reports/profit-loss/html?{PERIOD}")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")

    # no raw markup from the account name reaches the page
    assert "<script>" not in r.text
    assert "&lt;script&gt;" in r.text

    # every HTML cell equals the CSV cell in the same position
    html_rows = _html_cells(r.text)
    # the CSV starts with a byte-order mark; the page carries no blank rows
    csv_nonempty = [[c.lstrip("\ufeff") for c in row] for row in csv_rows if any(c != "" for c in row)]
    assert len(html_rows) == len(csv_nonempty)
    for h_row, c_row in zip(html_rows, csv_nonempty):
        assert h_row == c_row, (h_row, c_row)

    # the net operating income row carries the hand-computed 6.00
    noi = [row for row in html_rows if "Net Income" in row or "Net Operating Income" in row]
    assert noi and noi[0][-1] == "6.00", noi

    # the name survives the round trip exactly
    flat = [c for row in html_rows for c in row]
    assert any(NAME in c for c in flat)
