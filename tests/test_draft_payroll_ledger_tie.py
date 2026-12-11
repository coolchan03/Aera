"""DRAFT ledger tie for payroll (M16.03), correction reversal (M16.04) and filings.

Synthetic rate and percentages. Hand-computed, real journal boundary, real database.
Run R1 (80 regular, 5 overtime): gross 1925.00, withholding 192.50, employer tax 147.26,
  deductions 75.00, net 1657.50. Posted 2026-07-14, paid 2026-07-15.
R1 corrected to R2 (80 regular, 0 overtime): gross 1760.00, withholding 176.00,
  employer tax 134.64, deductions 75.00, net 1509.00.
Reversal of R1's postings, then R2 posted and paid.
Expected ledger: 6110 = 1760.00; 6120 = 134.64; 2300 = -310.64 (credit, withholding + employer
tax owed on R2); 2370 = -75.00; 1000 = -1509.00.
"""

from datetime import date
from decimal import Decimal as D

from app.models.draft_payroll import DraftFilingRecord
from app.services.drafts import filing_store as FS
from app.services.drafts import payroll_ledger as PL
from app.services.drafts import payroll_store as PS

KW = {"overtime_multiplier": "1.5", "withholding_pct": "10", "employer_pct": "7.65"}
HEALTH = [{"name": "health", "amount": "75.00"}]


def _emp(db):
    e = PS.add_employee(db, "Dana Synthetic")
    PS.set_rate(db, e.id, date(2026, 7, 1), D("22.00"))
    return e


def test_a_corrected_paid_run_is_reversed_in_the_ledger_and_the_books_tie(db_session, seed_accounts):
    e = _emp(db_session)
    r1 = PS.create_run(db_session, "R1", "Preparer")
    PS.add_pay(db_session, r1, e.id, date(2026, 7, 1), "80", "5", deductions=HEALTH, **KW)
    PS.approve(db_session, r1, "Reviewer A")
    PS.pay(db_session, r1)
    PL.post_run(db_session, r1, date(2026, 7, 14))
    PL.pay_run(db_session, r1, date(2026, 7, 15))

    r2 = PS.correct(db_session, r1, "R2", "Preparer",
                    [{"employee_id": e.id, "period_start": date(2026, 7, 1), "regular_hours": "80",
                      "overtime_hours": "0", "deductions": HEALTH}], **KW)
    PL.reverse_run(db_session, r1, date(2026, 7, 16))
    PS.approve(db_session, r2, "Reviewer A")
    PS.pay(db_session, r2)
    PL.post_run(db_session, r2, date(2026, 7, 17))
    PL.pay_run(db_session, r2, date(2026, 7, 18))
    db_session.commit()

    assert PL.ledger_balance(db_session, "6110") == D("1760.00")
    assert PL.ledger_balance(db_session, "6120") == D("134.64")
    assert PL.ledger_balance(db_session, "2300") == D("-310.64")
    assert PL.ledger_balance(db_session, "2370") == D("-75.00")
    assert PL.ledger_balance(db_session, "1000") == D("-1509.00")
    assert PL.reconcile(db_session)["matches"] is True


def test_several_paid_runs_and_a_filing_remittance_tie_to_the_ledger(db_session, seed_accounts):
    a = _emp(db_session)
    b = PS.add_employee(db_session, "Erin Synthetic")
    PS.set_rate(db_session, b.id, date(2026, 7, 1), D("20.00"))
    run = PS.create_run(db_session, "R10", "Preparer")
    PS.add_pay(db_session, run, a.id, date(2026, 7, 1), "80", "0", deductions=HEALTH, **KW)  # gross 1760, net 1509.00 (stored)
    PS.add_pay(db_session, run, b.id, date(2026, 7, 1), "80", "0", **KW)                     # gross 1600, net 1440.00
    PS.approve(db_session, run, "Reviewer A")
    PS.pay(db_session, run)
    PL.post_run(db_session, run, date(2026, 7, 14))
    PL.pay_run(db_session, run, date(2026, 7, 15))

    rules = {"CityA": [(date(2026, 1, 1), {"version": "A-2026a"})]}
    filing = FS.file_return(db_session, rules, "CityA", "2026-07", "35.00", date(2026, 8, 1))
    PL.remit_filing(db_session, filing, date(2026, 8, 5))
    db_session.commit()

    assert PL.ledger_balance(db_session, "6110") == D("3360.00")      # 1760 + 1600
    assert PL.ledger_balance(db_session, "2200") == D("35.00")         # remitted tax debited
    assert PL.ledger_balance(db_session, "1000") == D("-2984.00")      # net pay 1509 + 1440 plus remittance 35
    assert PL.reconcile(db_session)["matches"] is True
