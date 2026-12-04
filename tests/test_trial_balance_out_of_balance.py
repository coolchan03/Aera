"""2.4: a Trial Balance that does not foot names the transactions behind the
difference, not only the total (checklist 2.4).

A transaction written outside the app's posting can leave debits and
credits unequal. The Trial Balance then reports the gap and lists each
transaction that causes it, with its date, the amounts and its difference.
"""

from datetime import date
from decimal import Decimal

from app.models.transactions import Transaction, TransactionLine

PERIOD = "start_date=2026-01-01&end_date=2026-12-31"


def _entry(db_session, lines, when=date(2026, 3, 1)):
    txn = Transaction(date=when, description="seeded", source_type="manual")
    db_session.add(txn)
    db_session.flush()
    for account_id, debit, credit in lines:
        db_session.add(
            TransactionLine(
                transaction_id=txn.id,
                account_id=account_id,
                debit=Decimal(debit),
                credit=Decimal(credit),
            )
        )
    db_session.commit()
    return txn


def test_a_balanced_trial_balance_lists_no_out_of_balance_transactions(
    client, seed_accounts
):
    r = client.get(f"/api/reports/trial-balance?{PERIOD}")
    assert r.status_code == 200, r.text
    tb = r.json()
    assert tb["difference"] == 0
    assert tb["out_of_balance"] == []


def test_an_unbalanced_transaction_is_named_on_the_trial_balance(
    client, db_session, seed_accounts
):
    a = seed_accounts
    txn = _entry(db_session, [(a["6000"].id, "12", "0"), (a["1000"].id, "0", "10")])
    tb = client.get(f"/api/reports/trial-balance?{PERIOD}").json()
    assert tb["difference"] == 2.0
    assert len(tb["out_of_balance"]) == 1
    row = tb["out_of_balance"][0]
    assert row["transaction_id"] == txn.id
    assert row["date"] == "2026-03-01"
    assert row["debit"] == 12.0
    assert row["credit"] == 10.0
    assert row["difference"] == 2.0


def test_a_transaction_after_the_end_date_is_not_named(
    client, db_session, seed_accounts
):
    a = seed_accounts
    _entry(
        db_session,
        [(a["6000"].id, "12", "0"), (a["1000"].id, "0", "10")],
        when=date(2027, 2, 1),
    )
    tb = client.get(f"/api/reports/trial-balance?{PERIOD}").json()
    assert tb["out_of_balance"] == []
