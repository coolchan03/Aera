"""Independent bank reviewers must claim an imported withdrawal only once."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from threading import Barrier

import pytest
from fastapi import HTTPException, Request, Response
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base, enable_sqlite_tuning
from app.models.accounts import Account, AccountType
from app.models.banking import BankAccount, BankTransaction
from app.models.transactions import Transaction, TransactionLine
from app.routes import banking
from app.services.ofx_import import import_transactions


@pytest.fixture
def company(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'company.db'}")
    enable_sqlite_tuning(engine)
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as db:
            bank = Account(
                name="Checking", account_type=AccountType.ASSET, bank_kind="bank"
            )
            loan = Account(name="Term loan", account_type=AccountType.LIABILITY)
            interest = Account(name="Loan interest", account_type=AccountType.EXPENSE)
            db.add_all([bank, loan, interest])
            db.flush()
            feed = BankAccount(name="Checking feed", account_id=bank.id)
            db.add(feed)
            db.flush()
            imported = import_transactions(
                db,
                feed.id,
                [
                    {
                        "date": date(2026, 9, 15),
                        "amount": Decimal("-600.00"),
                        "fitid": "payment-1",
                        "payee": "Lender",
                    }
                ],
            )
            assert imported["imported"] == 1
            row = db.query(BankTransaction).one()
            row.category_account_id = interest.id
            db.commit()
            body = dict(
                account_id=bank.id,
                statement_date=row.date,
                payment_amount="600",
                principal_account_id=loan.id,
                interest_account_id=interest.id,
            )
            case = engine, row.id, feed.id, body
        yield case
    finally:
        engine.dispose()


def _claim(db, case, intent):
    _, row_id, feed_id, body = case
    if intent == "bulk":
        return banking.feed_add_all(feed_id, banking.FeedAddAll(line_ids=[row_id]), db)
    if intent == "add":
        return banking.statement_add(
            row_id,
            banking.StatementAdd(category_account_id=body["interest_account_id"]),
            db,
        )
    request = Request({"type": "http", "method": "POST", "headers": []})
    response = Response()
    allocation = banking.LoanPaymentAllocation(**body, interest_amount=intent)
    posted = banking.record_loan_payment(row_id, allocation, request, response, db)
    assert response.status_code == 200
    return posted.model_dump()


def _assert_posted(case, winner):
    engine, row_id, _, body = case
    expense = Decimal("600") if winner == "add" else Decimal(winner)
    principal = Decimal("600") - expense
    with Session(engine) as db:
        txn = db.query(Transaction).one()
        row = db.query(BankTransaction).one()
        assert (txn.source_type, txn.source_id) == ("bank_entry", row_id)
        assert (row.match_status, row.transaction_id) == ("added", txn.id)
        bank_line = db.get(TransactionLine, row.transaction_line_id)
        assert (bank_line.transaction_id, bank_line.account_id, bank_line.cleared) == (
            txn.id,
            body["account_id"],
            True,
        )
        expected = {
            body["account_id"]: (0, Decimal("600")),
            body["interest_account_id"]: (expense, 0),
        }
        if principal:
            expected[body["principal_account_id"]] = (principal, 0)
        lines = db.query(TransactionLine).all()
        assert len(lines) == len(expected)
        assert {
            line.account_id: (line.debit, line.credit) for line in lines
        } == expected
        assert {a.id: a.balance for a in db.query(Account)} == {
            body["account_id"]: -Decimal("600"),
            body["interest_account_id"]: expense,
            body["principal_account_id"]: -principal,
        }


@pytest.mark.parametrize("competitor", ["70", "add"])
def test_two_unkeyed_reviewers_claim_one_payment(company, competitor):
    engine, row_id, _, _ = company
    ready = Barrier(2)

    def reviewer(intent):
        with Session(engine) as db:
            # Hold a strong reference so the identity map retains the stale row.
            row = db.get(BankTransaction, row_id)
            assert row.match_status == "unmatched"
            ready.wait(timeout=10)
            try:
                result = _claim(db, company, intent)
            except HTTPException as exc:
                return intent, exc.status_code, exc.detail
            assert result["match_status"] == "added"
            return intent, 200, result

    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(reviewer, ("60", competitor)))
    successes = [intent for intent, status, _ in results if status == 200]
    assert len(successes) == 1, f"Successful claimants: {successes}"
    winner = successes[0]
    loser, status, detail = next(result for result in results if result[1] != 200)
    if loser == "add":
        assert status == 400 and "already in the books" in detail
    else:
        assert status == 409 and "no longer awaiting review" in detail
    _assert_posted(company, winner)


@pytest.mark.parametrize("intent", ["add", "bulk"])
def test_stale_add_cannot_overwrite_completed_loan(company, intent):
    engine, row_id, _, _ = company
    with Session(engine) as stale, Session(engine) as winner:
        row = stale.get(BankTransaction, row_id)
        assert row.match_status == "unmatched"
        assert _claim(winner, company, "60")["match_status"] == "added"
        if intent == "add":
            with pytest.raises(HTTPException, match="already in the books") as refused:
                _claim(stale, company, intent)
            assert refused.value.status_code == 400
        else:
            result = _claim(stale, company, intent)
            assert result["added"] == 0
            assert [(s["id"], s["reason"]) for s in result["skipped"]] == [
                (row_id, "That line is already in the books")
            ]
    _assert_posted(company, "60")


@pytest.mark.parametrize("route", ["preview", "candidates"])
def test_review_reads_leave_sqlite_write_lock_free(company, route):
    engine, row_id, _, body = company
    with Session(engine) as db:
        if route == "preview":
            allocation = banking.LoanPaymentAllocation(**body, interest_amount="60")
            assert (
                banking.preview_loan_payment(row_id, allocation, db)["principal_amount"]
                == "540.00"
            )
        else:
            assert banking.statement_candidates(row_id, db=db) == []
        assert not db.connection().connection.dbapi_connection.in_transaction
