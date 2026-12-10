"""M10.02: a summary total drills through its account lines to the source transaction.

The P&L income total equals the sum of the drill-down lines for its accounts, and
each drill-down line names the transaction it came from.
"""

from datetime import date
from decimal import Decimal

from app.models.transactions import Transaction, TransactionLine


def test_summary_total_drills_to_source_transactions(client, db_session, seed_accounts):
    a = seed_accounts
    sources = []
    for amount, when in (("300", date(2026, 2, 1)), ("45.50", date(2026, 5, 9))):
        txn = Transaction(date=when, description=f"sale {amount}", source_type="manual")
        db_session.add(txn)
        db_session.flush()
        db_session.add(TransactionLine(transaction_id=txn.id, account_id=a["1000"].id, debit=Decimal(amount), credit=Decimal("0")))
        db_session.add(TransactionLine(transaction_id=txn.id, account_id=a["4000"].id, debit=Decimal("0"), credit=Decimal(amount)))
        db_session.commit()
        sources.append(txn.id)

    period = "start_date=2026-01-01&end_date=2026-12-31"
    pl = client.get(f"/api/reports/profit-loss?{period}").json()
    total = pl["total_operating_income"]
    sales = [r for r in pl["tree"]["income"] if r.get("account_id") == a["4000"].id][0]

    drill = client.get(f"/api/reports/account-transactions?account_id={a['4000'].id}&{period}").json()
    assert round(drill["period_net"], 2) == round(sales["amount"], 2) == round(total, 2) == 345.5
    assert drill["period_net"] == 345.5
    lines = drill["entries"]
    txn_ids = {ln.get("transaction_id") for ln in lines}
    assert set(sources) <= txn_ids
