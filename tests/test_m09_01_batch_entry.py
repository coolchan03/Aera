"""M09.01: batch entry with explicit approval and period locks.

Expected values are literal here. Balances are summed straight from the
transaction lines the test database holds, not read from the code under test.
"""

from decimal import Decimal

from app.models.transactions import Transaction, TransactionLine

EXPENSE = "6900"
CASH = "1000"


def _entry(accounts, day, amount, text, debit_no=EXPENSE, credit_no=CASH):
    return {
        "date": day,
        "description": text,
        "lines": [
            {"account_id": accounts[debit_no].id, "debit": amount, "credit": "0"},
            {"account_id": accounts[credit_no].id, "debit": "0", "credit": amount},
        ],
    }


def _batch(approved, entries):
    return {"approved": approved, "entries": entries}


def _balance(db, account):
    db.expire_all()
    lines = (
        db.query(TransactionLine)
        .filter(TransactionLine.account_id == account.id)
        .all()
    )
    return sum((Decimal(str(ln.debit or 0)) - Decimal(str(ln.credit or 0))) for ln in lines)


def _txn_count(db):
    db.expire_all()
    return db.query(Transaction).count()


def _close(client, day):
    r = client.put("/api/settings", json={"closing_date": day})
    assert r.status_code in (200, 201), r.text


def test_an_unapproved_batch_writes_nothing(client, db_session, seed_accounts):
    accounts = seed_accounts
    before = _txn_count(db_session)
    r = client.post(
        "/api/journal/batch",
        json=_batch(False, [_entry(accounts, "2026-03-05", "125.25", "Supplies")]),
    )
    assert r.status_code == 400, r.text
    assert _txn_count(db_session) == before
    assert _balance(db_session, accounts[EXPENSE]) == Decimal("0")


def test_an_approved_batch_posts_every_entry_exactly(client, db_session, seed_accounts):
    accounts = seed_accounts
    before = _txn_count(db_session)
    batch = _batch(
        True,
        [
            _entry(accounts, "2026-03-05", "125.25", "Supplies"),
            _entry(accounts, "2026-03-06", "10.00", "Postage"),
            _entry(accounts, "2026-03-07", "0.75", "Bank fee"),
        ],
    )
    r = client.post("/api/journal/batch", json=batch)
    assert r.status_code == 201, r.text
    assert r.json()["posted"] == 3
    assert _txn_count(db_session) == before + 3
    # 125.25 + 10.00 + 0.75 = 136.00 out of cash into expense
    assert _balance(db_session, accounts[EXPENSE]) == Decimal("136.00")
    assert _balance(db_session, accounts[CASH]) == Decimal("-136.00")


def test_a_locked_entry_refuses_the_whole_batch(client, db_session, seed_accounts):
    accounts = seed_accounts
    _close(client, "2026-03-06")
    before = _txn_count(db_session)
    batch = _batch(
        True,
        [
            _entry(accounts, "2026-03-07", "20.00", "Open period"),
            _entry(accounts, "2026-03-06", "30.00", "Closed day"),
            _entry(accounts, "2026-03-08", "40.00", "Open period too"),
        ],
    )
    r = client.post("/api/journal/batch", json=batch)
    assert r.status_code == 403, r.text
    assert "Batch entry 2" in r.json()["detail"]
    assert _txn_count(db_session) == before
    assert _balance(db_session, accounts[EXPENSE]) == Decimal("0")


def test_an_unbalanced_entry_rolls_back_the_entries_before_it(
    client, db_session, seed_accounts
):
    accounts = seed_accounts
    before = _txn_count(db_session)
    unbalanced = {
        "date": "2026-03-09",
        "description": "Does not balance",
        "lines": [
            {"account_id": accounts[EXPENSE].id, "debit": "10.00", "credit": "0"},
            {"account_id": accounts[CASH].id, "debit": "0", "credit": "9.00"},
        ],
    }
    batch = _batch(
        True,
        [
            _entry(accounts, "2026-03-05", "50.00", "Good first"),
            unbalanced,
        ],
    )
    r = client.post("/api/journal/batch", json=batch)
    assert r.status_code == 400, r.text
    assert "Nothing was saved" in r.json()["detail"]
    assert _txn_count(db_session) == before
    assert _balance(db_session, accounts[EXPENSE]) == Decimal("0")
