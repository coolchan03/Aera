"""M09.04: prepaid and accrual schedules across period boundaries, revisions
and duplicate runs.

Every expected amount below is worked out by hand in the comment beside it.
Balances are summed from the transaction lines in the test database.
"""

from datetime import date
from decimal import Decimal

import pytest

from app.models.schedules import AmortScheduleRevision
from app.models.transactions import Transaction, TransactionLine
from app.services import schedules as sc

PREPAID_ACCT = "1400"  # Prepaid Expenses (asset)
ACCRUAL_ACCT = "2500"  # Other Current Liabilities
EXPENSE_ACCT = "6300"  # Insurance


def D(x):
    return Decimal(x)


def _balance(db, account):
    db.expire_all()
    lines = db.query(TransactionLine).filter(TransactionLine.account_id == account.id).all()
    return sum((D(ln.debit or 0) - D(ln.credit or 0) for ln in lines), D("0"))


def _txn_count(db):
    db.expire_all()
    return db.query(Transaction).filter(Transaction.source_type == "amort_schedule_run").count()


# ---------------------------------------------------------------------------
# The straight-line engine, against hand-computed amounts
# ---------------------------------------------------------------------------


def test_straight_line_splits_evenly_and_puts_the_cents_on_the_last_month():
    # 1000.00 / 3 = 333.33 remainder 0.01: 333.33, 333.33, 333.34
    assert sc.straight_line(D("1000.00"), 3) == [D("333.33"), D("333.33"), D("333.34")]
    # 100.00 / 6 = 16.66 remainder 0.04: five 16.66 and a 16.70
    assert sc.straight_line(D("100.00"), 6) == [D("16.66")] * 5 + [D("16.70")]
    # 1200.00 / 12 = 100.00 exactly
    assert sc.straight_line(D("1200.00"), 12) == [D("100.00")] * 12
    assert sum(sc.straight_line(D("1000.00"), 3)) == D("1000.00")


def test_straight_line_refuses_no_months_and_negative_totals():
    with pytest.raises(ValueError):
        sc.straight_line(D("10.00"), 0)
    with pytest.raises(ValueError):
        sc.straight_line(D("-10.00"), 2)


def test_month_arithmetic_crosses_the_year_end():
    assert sc.window(date(2026, 11, 15), 3) == [date(2026, 11, 1), date(2026, 12, 1), date(2027, 1, 1)]
    assert sc.month_end(date(2028, 2, 10)) == date(2028, 2, 29)  # leap year
    assert sc.month_end(date(2027, 2, 10)) == date(2027, 2, 28)


# ---------------------------------------------------------------------------
# Periods across the year boundary
# ---------------------------------------------------------------------------


def test_an_accrual_across_the_year_end_posts_each_month_on_its_last_day(
    db_session, seed_accounts
):
    accounts = seed_accounts
    sched = sc.create_schedule(
        db_session,
        kind="accrual",
        name="Accrued audit fee",
        balance_account_id=accounts[ACCRUAL_ACCT].id,
        expense_account_id=accounts[EXPENSE_ACCT].id,
        total=D("1000.00"),
        months=3,
        start_period=date(2026, 11, 15),
        actor="Preparer",
    )
    posted = sc.run_through(db_session, sched.id, date(2027, 1, 15), actor="Preparer")
    assert posted == [date(2026, 11, 1), date(2026, 12, 1), date(2027, 1, 1)]

    # 333.33 + 333.33 + 333.34 = 1000.00
    assert _balance(db_session, accounts[EXPENSE_ACCT]) == D("1000.00")
    assert _balance(db_session, accounts[ACCRUAL_ACCT]) == D("-1000.00")
    db_session.expire_all()
    dates = sorted(
        t.date
        for t in db_session.query(Transaction).filter(Transaction.source_type == "amort_schedule_run").all()
    )
    assert dates == [date(2026, 11, 30), date(2026, 12, 31), date(2027, 1, 31)]
    amounts = sorted(
        ln.debit
        for ln in db_session.query(TransactionLine)
        .filter(TransactionLine.account_id == accounts[EXPENSE_ACCT].id)
        .all()
    )
    assert amounts == [D("333.33"), D("333.33"), D("333.34")]


def test_a_prepaid_run_in_a_later_month_uses_that_months_share(db_session, seed_accounts):
    accounts = seed_accounts
    sched = sc.create_schedule(
        db_session,
        kind="prepaid",
        name="Prepaid policy",
        balance_account_id=accounts[PREPAID_ACCT].id,
        expense_account_id=accounts[EXPENSE_ACCT].id,
        total=D("1000.00"),
        months=3,
        start_period=date(2026, 11, 1),
        actor="Preparer",
    )
    # the third month holds the last 0.01: it is 333.34 even when run first
    assert sc.run_period(db_session, sched.id, date(2027, 1, 10), actor="Preparer") is True
    assert sc.posted_total(db_session, sched.id) == D("333.34")


# ---------------------------------------------------------------------------
# Revisions keep what is posted, and a re-run does not post again
# ---------------------------------------------------------------------------


def test_a_revision_keeps_posted_months_and_a_rerun_does_not_double_post(
    db_session, seed_accounts
):
    accounts = seed_accounts
    sched = sc.create_schedule(
        db_session,
        kind="prepaid",
        name="Insurance premium",
        balance_account_id=accounts[PREPAID_ACCT].id,
        expense_account_id=accounts[EXPENSE_ACCT].id,
        total=D("1200.00"),
        months=12,
        start_period=date(2026, 1, 1),
        actor="Preparer",
    )
    assert sc.run_period(db_session, sched.id, date(2026, 1, 1), actor="Preparer") is True
    assert sc.run_period(db_session, sched.id, date(2026, 2, 1), actor="Preparer") is True
    assert sc.posted_total(db_session, sched.id) == D("200.00")  # 100 + 100

    # raise the premium to 1500.00 over the same 12 months
    # posted 200.00, left 1300.00 over the 10 unposted months = 130.00 each
    sc.revise(db_session, sched.id, total=D("1500.00"), months=12, start_period=date(2026, 1, 1), actor="Reviewer A")
    rows = sc.plan(db_session, sched)
    assert [r["amount"] for r in rows[:2]] == [D("100.00"), D("100.00")]
    assert all(r["amount"] == D("130.00") for r in rows[2:])
    assert sum(r["amount"] for r in rows) == D("1500.00")

    assert sc.run_period(db_session, sched.id, date(2026, 3, 1), actor="Preparer") is True
    assert _txn_count(db_session) == 3
    # the same month asked again posts nothing
    assert sc.run_period(db_session, sched.id, date(2026, 3, 1), actor="Preparer") is False
    assert sc.run_through(db_session, sched.id, date(2026, 3, 31), actor="Preparer") == []
    assert _txn_count(db_session) == 3

    # 100 + 100 + 130 = 330 relieved from prepaid; nothing else moved
    assert _balance(db_session, accounts[EXPENSE_ACCT]) == D("330.00")
    assert _balance(db_session, accounts[PREPAID_ACCT]) == D("-330.00")
    # the rest of the year: nine months at 130 = 1170, and 330 + 1170 = 1500
    rest = [r for r in sc.plan(db_session, sched) if not r["posted"]]
    assert len(rest) == 9 and all(r["amount"] == D("130.00") for r in rest)
    assert sc.posted_total(db_session, sched.id) + sum(r["amount"] for r in rest) == D("1500.00")

    history = db_session.query(AmortScheduleRevision).filter_by(schedule_id=sched.id).order_by(
        AmortScheduleRevision.revision
    ).all()
    assert [(h.revision, h.total) for h in history] == [(1, D("1200.00")), (2, D("1500.00"))]


def test_a_revision_cannot_take_back_a_posted_month(db_session, seed_accounts):
    accounts = seed_accounts
    sched = sc.create_schedule(
        db_session,
        kind="prepaid",
        name="Software license",
        balance_account_id=accounts[PREPAID_ACCT].id,
        expense_account_id=accounts[EXPENSE_ACCT].id,
        total=D("1200.00"),
        months=12,
        start_period=date(2026, 1, 1),
        actor="Preparer",
    )
    sc.run_period(db_session, sched.id, date(2026, 1, 1), actor="Preparer")  # 100.00 posted
    # below what is posted: refused, and the terms stay as they were
    with pytest.raises(ValueError):
        sc.revise(db_session, sched.id, total=D("50.00"), months=12, start_period=date(2026, 1, 1), actor="x")
    # a window that drops the posted January: refused
    with pytest.raises(ValueError):
        sc.revise(db_session, sched.id, total=D("1200.00"), months=12, start_period=date(2026, 2, 1), actor="x")
    db_session.expire_all()
    assert sched.total == D("1200.00") and sched.revision == 1
    assert sc.posted_total(db_session, sched.id) == D("100.00")


def test_a_run_outside_the_schedule_posts_nothing(db_session, seed_accounts):
    accounts = seed_accounts
    sched = sc.create_schedule(
        db_session,
        kind="accrual",
        name="Bonus accrual",
        balance_account_id=accounts[ACCRUAL_ACCT].id,
        expense_account_id=accounts[EXPENSE_ACCT].id,
        total=D("600.00"),
        months=2,
        start_period=date(2026, 5, 1),
        actor="Preparer",
    )
    before = _txn_count(db_session)
    with pytest.raises(ValueError):
        sc.run_period(db_session, sched.id, date(2026, 7, 1), actor="Preparer")
    assert _txn_count(db_session) == before
