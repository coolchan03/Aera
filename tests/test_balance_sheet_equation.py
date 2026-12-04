"""2.5: the Balance Sheet states whether assets equal liabilities plus equity,
and when it does not, the gap and where to look (checklist 2.5).
"""

from datetime import date
from decimal import Decimal

from app.models.transactions import Transaction, TransactionLine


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


def test_a_balanced_book_says_so(client, seed_accounts):
    a = seed_accounts
    client.post(
        "/api/journal",
        json={
            "date": "2026-03-01",
            "description": "cash sale",
            "lines": [
                {"account_id": a["1000"].id, "debit": "100.00"},
                {"account_id": a["4000"].id, "credit": "100.00"},
            ],
        },
    )
    bs = client.get("/api/reports/balance-sheet?as_of_date=2026-12-31").json()
    eq = bs["equation"]
    assert eq["balanced"] is True
    assert eq["gap"] == 0
    assert eq["fix"] == ""


def test_an_unbalanced_book_shows_the_gap_and_a_fix_path(
    client, db_session, seed_accounts
):
    a = seed_accounts
    _entry(db_session, [(a["6000"].id, "12", "0"), (a["1000"].id, "0", "10")])
    bs = client.get("/api/reports/balance-sheet?as_of_date=2026-12-31").json()
    eq = bs["equation"]
    assert eq["balanced"] is False
    assert eq["gap"] == 2.0
    assert "Trial Balance" in eq["fix"]
