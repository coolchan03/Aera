"""M12.02 (CSV part): account names with commas, quotes and Unicode round-trip through the P&L CSV.

HTML escaping is not covered here: the P&L has no HTML export.
"""

import csv
import io
from datetime import date
from decimal import Decimal

from app.models.transactions import Transaction, TransactionLine

NAME = 'Sales, "Retail" – café 日本'


def test_csv_quotes_and_unicode_round_trip(client, db_session, seed_accounts):
    a = seed_accounts
    acct = a["4000"]
    acct.name = NAME
    db_session.commit()
    t = Transaction(date=date(2026, 8, 1), description="sale", source_type="manual")
    db_session.add(t)
    db_session.flush()
    db_session.add(TransactionLine(transaction_id=t.id, account_id=a["1000"].id, debit=Decimal("10"), credit=Decimal("0")))
    db_session.add(TransactionLine(transaction_id=t.id, account_id=acct.id, debit=Decimal("0"), credit=Decimal("10")))
    db_session.commit()

    r = client.get("/api/reports/profit-loss/csv?start_date=2026-01-01&end_date=2026-12-31")
    assert r.status_code == 200
    rows = list(csv.reader(io.StringIO(r.text)))
    cells = [c for row in rows for c in row]
    assert any(NAME in c for c in cells), cells
