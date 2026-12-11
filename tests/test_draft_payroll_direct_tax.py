"""DRAFT ledger tie for direct deposit and payroll tax payments (M16.03). Synthetic rates.

Employee A: 80 regular hours at 22.00 = gross 1760.00, withholding 176.00, employer tax 134.64,
  health 75.00, net 1509.00.
Employee B: 80 regular hours at 20.00 = gross 1600.00, withholding 160.00, employer tax 122.40,
  net 1440.00.
Run paid: net 2949.00, withholding + employer tax owed 593.04 (336.00 + 257.04).
Direct deposit rows: A 1509.00, B 1440.00, total 2949.00.
Tax payments: 300.00 then 293.04 clears the run; the 300.00 is reversed and the liability reopens.
Expected after the reversal: 2300 = -300.00; 1000 = -3242.04.
"""

from datetime import date
from decimal import Decimal as D

import pytest

from app.models.draft_payroll import DraftLedgerLink
from app.services.drafts import payroll_ledger as PL
from app.services.drafts import payroll_store as PS

KW = {"overtime_multiplier": "1.5", "withholding_pct": "10", "employer_pct": "7.65"}
HEALTH = [{"name": "health", "amount": "75.00"}]


def _paid_run(db):
    a = PS.add_employee(db, "Ada Synthetic")
    PS.set_rate(db, a.id, date(2026, 7, 1), D("22.00"))
    b = PS.add_employee(db, "Ben Synthetic")
    PS.set_rate(db, b.id, date(2026, 7, 1), D("20.00"))
    run = PS.create_run(db, "R20", "Preparer")
    PS.add_pay(db, run, a.id, date(2026, 7, 1), "80", "0", deductions=HEALTH, **KW)
    PS.add_pay(db, run, b.id, date(2026, 7, 1), "80", "0", **KW)
    PS.approve(db, run, "Reviewer A")
    PS.pay(db, run)
    PL.post_run(db, run, date(2026, 7, 14))
    PL.pay_run(db, run, date(2026, 7, 15))
    return run


def test_direct_deposit_rows_match_each_employee_and_the_net_paid(db_session, seed_accounts):
    run = _paid_run(db_session)
    dd = PL.direct_deposit_rows(db_session, run)
    amounts = sorted(r["amount"] for r in dd["rows"])
    assert amounts == ["1440.00", "1509.00"]
    assert dd["total"] == "2949.00"
    db_session.commit()
    assert PL.reconcile(db_session)["matches"] is True


def test_tax_payments_are_capped_at_what_the_run_owes_and_tie_to_the_ledger(db_session, seed_accounts):
    run = _paid_run(db_session)
    first = PL.pay_tax(db_session, run, date(2026, 7, 20), "300.00")
    with pytest.raises(ValueError):
        PL.pay_tax(db_session, run, date(2026, 7, 21), "293.05")   # only 293.04 still owed
    with pytest.raises(ValueError):
        PL.pay_tax(db_session, run, date(2026, 7, 21), "0")
    PL.pay_tax(db_session, run, date(2026, 7, 21), "293.04")       # clears the run exactly
    with pytest.raises(ValueError):
        PL.pay_tax(db_session, run, date(2026, 7, 22), "0.01")
    db_session.commit()

    assert PL.ledger_balance(db_session, "2300") == D("0.00")     # 593.04 owed, 593.04 paid
    assert PL.ledger_balance(db_session, "1000") == D("-3542.04")  # net pay 2949.00 + tax 593.04
    assert PL.reconcile(db_session)["matches"] is True


def test_reversing_a_tax_payment_reopens_the_liability_in_the_ledger(db_session, seed_accounts):
    run = _paid_run(db_session)
    first = PL.pay_tax(db_session, run, date(2026, 7, 20), "300.00")
    PL.pay_tax(db_session, run, date(2026, 7, 21), "293.04")
    PL.reverse_tax_payment(db_session, first, date(2026, 7, 23))
    db_session.commit()

    assert PL.ledger_balance(db_session, "2300") == D("-300.00")
    assert PL.ledger_balance(db_session, "1000") == D("-3242.04")
    assert PL.reconcile(db_session)["matches"] is True
    # the reopened 300.00 can be paid again, and no more
    PL.pay_tax(db_session, run, date(2026, 7, 24), "300.00")
    with pytest.raises(ValueError):
        PL.pay_tax(db_session, run, date(2026, 7, 24), "0.01")
    db_session.commit()
    assert PL.ledger_balance(db_session, "2300") == D("0.00")
