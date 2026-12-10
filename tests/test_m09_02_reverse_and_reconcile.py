"""M09.02: reverse an entry, and refuse a reversal that a completed
reconciliation depends on, with the reason stated.

Expected values are literal here. Balances are summed from the transaction
lines in the test database, not read from the code under test.
"""

from datetime import date
from decimal import Decimal

from app.models.banking import Reconciliation, ReconciliationStatus
from app.models.transactions import Transaction, TransactionLine

EXPENSE = "6900"
CASH = "1000"


def _post_entry(client, accounts, day, amount, text):
    body = {
        "date": day,
        "description": text,
        "lines": [
            {"account_id": accounts[EXPENSE].id, "debit": amount, "credit": "0"},
            {"account_id": accounts[CASH].id, "debit": "0", "credit": amount},
        ],
    }
    r = client.post("/api/journal", json=body)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _balance(db, account):
    db.expire_all()
    lines = db.query(TransactionLine).filter(TransactionLine.account_id == account.id).all()
    return sum(
        (Decimal(str(ln.debit or 0)) - Decimal(str(ln.credit or 0))) for ln in lines
    )


def _txn_count(db):
    db.expire_all()
    return db.query(Transaction).count()


def test_reversing_an_unreconciled_entry_nets_the_ledger_to_zero(
    client, db_session, seed_accounts
):
    accounts = seed_accounts
    entry_id = _post_entry(client, accounts, "2026-03-10", "500.00", "Office rent")
    assert _balance(db_session, accounts[EXPENSE]) == Decimal("500.00")

    r = client.post(f"/api/journal/{entry_id}/void")
    assert r.status_code == 200, r.text

    # the original and its reversal both stay on the books; the balance is zero
    db_session.expire_all()
    reversal = (
        db_session.query(Transaction)
        .filter(Transaction.source_id == entry_id, Transaction.source_type == "manual_void")
        .all()
    )
    assert len(reversal) == 1
    assert _balance(db_session, accounts[EXPENSE]) == Decimal("0")
    assert _balance(db_session, accounts[CASH]) == Decimal("0")


def test_a_reconciled_entry_refuses_reversal_and_nothing_changes(
    client, db_session, seed_accounts
):
    accounts = seed_accounts
    entry_id = _post_entry(client, accounts, "2026-03-10", "500.00", "Bank charge")

    recon = Reconciliation(
        account_id=accounts[CASH].id,
        statement_date=date(2026, 3, 31),
        statement_balance=Decimal("-500.00"),
        beginning_balance=Decimal("0"),
        cleared_total=Decimal("-500.00"),
        status=ReconciliationStatus.COMPLETED,
    )
    db_session.add(recon)
    db_session.flush()
    cash_line = (
        db_session.query(TransactionLine)
        .filter(
            TransactionLine.transaction_id == entry_id,
            TransactionLine.account_id == accounts[CASH].id,
        )
        .one()
    )
    cash_line.reconciliation_id = recon.id
    db_session.commit()

    before = _txn_count(db_session)
    r = client.post(f"/api/journal/{entry_id}/void")
    assert r.status_code == 400, r.text
    assert "completed reconciliation" in r.json()["detail"]
    assert _txn_count(db_session) == before
    assert _balance(db_session, accounts[EXPENSE]) == Decimal("500.00")
    assert _balance(db_session, accounts[CASH]) == Decimal("-500.00")
