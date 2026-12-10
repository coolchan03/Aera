"""M10.01: each core statement reconciles to the same committed ledger.

Posts a small committed book, then checks that Profit & Loss net income,
the Balance Sheet, and the Cash Flow net income all come from one ledger.
"""

from decimal import Decimal
from datetime import date

from app.models.transactions import Transaction, TransactionLine


def _post(db_session, when, lines):
    txn = Transaction(date=when, description="m10", source_type="manual")
    db_session.add(txn)
    db_session.flush()
    for account_id, debit, credit in lines:
        db_session.add(TransactionLine(transaction_id=txn.id, account_id=account_id,
                                       debit=Decimal(debit), credit=Decimal(credit)))
    db_session.commit()


def test_statements_agree_on_one_committed_ledger(client, db_session, seed_accounts):
    a = seed_accounts
    _post(db_session, date(2026, 2, 1), [(a["1000"].id, "500", "0"), (a["4000"].id, "0", "500")])
    _post(db_session, date(2026, 3, 1), [(a["6000"].id, "120", "0"), (a["1000"].id, "0", "120")])
    _post(db_session, date(2026, 4, 1), [(a["1000"].id, "80", "0"), (a["4000"].id, "0", "80")])

    start, end = "2026-01-01", "2026-12-31"
    pl = client.get(f"/api/reports/profit-loss?start_date={start}&end_date={end}").json()
    bs = client.get(f"/api/reports/balance-sheet?as_of_date={end}").json()
    cf = client.get(f"/api/reports/cash-flow?start_date={start}&end_date={end}").json()

    net_income = round(pl["net_operating_income"] + pl["net_other_income"], 2)
    assert net_income == 460.0

    # the balance sheet balances, and its equity is the period's net income (no prior equity)
    assert bs["equation"]["balanced"] is True
    assert round(bs["total_equity"], 2) == net_income

    # the cash flow statement starts from the same net income
    assert round(cf["net_income"], 2) == net_income
