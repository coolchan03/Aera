"""DRAFT M16.03 (ledger integration): one payroll run posted through the real
journal boundary, then net pay paid, and liabilities tied to the expected figures.

Figures from tests/test_draft_payroll.py (synthetic rate and percentages):
gross 1925.00 (wages 6110), employer tax 147.26 (6120), withholding 192.50 and
employer tax 147.26 owed to 2300, deductions 75.00 to 2370, net 1657.50 to 2300.
Paying net pay: Dr 2300 1657.50, Cr 1000 1657.50.
Expected after payment: 2300 = -339.76 (withholding + employer tax still owed),
2370 = -75.00, 6110 = 1925.00, 6120 = 147.26, 1000 = -1657.50.
"""

from datetime import date
from decimal import Decimal as D

from app.models.accounts import Account
from app.models.transactions import TransactionLine
from app.services.accounting import create_journal_entry
from app.services.drafts import payroll as P


def _bal(db, number):
    acct = db.query(Account).filter(Account.account_number == number).one()
    db.expire_all()
    rows = db.query(TransactionLine).filter(TransactionLine.account_id == acct.id).all()
    return sum((D(str(r.debit or 0)) - D(str(r.credit or 0))) for r in rows)


def test_a_payroll_run_and_its_payment_tie_to_the_ledger(db_session, seed_accounts):
    emp = {"id": "E1", "rates": [(date(2026, 7, 1), "22.00")], "deductions": [{"name": "health", "amount": "75.00"}]}
    pay = P.compute_pay(emp, date(2026, 7, 1), "80", "5", overtime_multiplier="1.5",
                        withholding_pct="10", employer_pct="7.65")
    a = {n: seed_accounts[n].id for n in ("6110", "6120", "2300", "2370", "1000")}
    lines = [
        {"account_id": a["6110"], "debit": pay["gross"], "credit": D("0")},
        {"account_id": a["6120"], "debit": pay["employer_tax"], "credit": D("0")},
        {"account_id": a["2300"], "debit": D("0"), "credit": pay["withholding"] + pay["employer_tax"]},
        {"account_id": a["2370"], "debit": D("0"), "credit": pay["deductions"]},
        {"account_id": a["2300"], "debit": D("0"), "credit": pay["net"]},
    ]
    create_journal_entry(db_session, date(2026, 7, 14), "Payroll run R1", lines, source_type="manual")
    create_journal_entry(db_session, date(2026, 7, 15), "Net pay E1", [
        {"account_id": a["2300"], "debit": pay["net"], "credit": D("0")},
        {"account_id": a["1000"], "debit": D("0"), "credit": pay["net"]},
    ], source_type="manual")
    db_session.commit()

    assert _bal(db_session, "6110") == D("1925.00")
    assert _bal(db_session, "6120") == D("147.26")
    assert _bal(db_session, "2300") == D("-339.76")  # withholding 192.50 + employer tax 147.26
    assert _bal(db_session, "2370") == D("-75.00")
    assert _bal(db_session, "1000") == D("-1657.50")
