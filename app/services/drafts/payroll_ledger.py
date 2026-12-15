"""DRAFT (M16.03, M16.04, M17.02-M17.04 ledger tie): payroll runs, payments, reversals and
filing remittances posted through the real journal boundary, and reconciled to the ledger.

Accounts: 6110 wages, 6120 employer payroll tax, 2300 payroll liabilities (withholding,
employer tax and net pay owed), 2370 deductions payable, 1000 cash, 2200 sales tax payable.
Every posting is stored as a DraftLedgerLink with its line spec so a reversal inverts exactly
what was posted.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

from sqlalchemy.orm import Session

from app.models.accounts import Account
from app.models.draft_payroll import DraftFilingRecord, DraftLedgerLink, DraftPayrollLine, DraftPayrollRun
from app.models.transactions import TransactionLine
from app.services.accounting import create_journal_entry

WAGES, ER_TAX, PAYROLL_LIAB, DEDUCTIONS, CASH, SALES_TAX = "6110", "6120", "2300", "2370", "1000", "2200"


def _acct(db: Session, number: str) -> int:
    a = db.query(Account).filter(Account.account_number == number).first()
    if a is None:
        raise LookupError(f"Account {number} is not in the chart")
    return a.id


def _spec_to_lines(db: Session, spec: list[dict]) -> list[dict]:
    return [{"account_id": _acct(db, s["account"]), "debit": Decimal(s["debit"]), "credit": Decimal(s["credit"])} for s in spec]


def _post(db: Session, when: date, text: str, spec: list[dict], kind: str, run_id=None, filing_id=None) -> DraftLedgerLink:
    txn = create_journal_entry(db, when, text, _spec_to_lines(db, spec), source_type="manual")
    db.flush()
    link = DraftLedgerLink(run_id=run_id, filing_id=filing_id, transaction_id=txn.id, kind=kind, spec=json.dumps(spec))
    db.add(link)
    db.flush()
    return link


def _totals(db: Session, run: DraftPayrollRun) -> dict:
    t = {"gross": Decimal("0"), "employer_tax": Decimal("0"), "withholding": Decimal("0"),
         "deductions": Decimal("0"), "net": Decimal("0")}
    for line in db.query(DraftPayrollLine).filter_by(run_id=run.id).all():
        if line.reversal:
            continue  # the original run's postings are reversed by reverse_run, not re-read here
        t["gross"] += Decimal(line.gross)
        t["employer_tax"] += Decimal(line.employer_tax)
        t["withholding"] += Decimal(line.withholding)
        t["deductions"] += Decimal(line.deductions)
        t["net"] += Decimal(line.net)
    return t


def post_run(db: Session, run: DraftPayrollRun, when: date) -> DraftLedgerLink:
    if run.status not in ("approved", "paid"):
        raise ValueError("Only an approved run is posted")
    t = _totals(db, run)
    spec = [
        {"account": WAGES, "debit": str(t["gross"]), "credit": "0"},
        {"account": ER_TAX, "debit": str(t["employer_tax"]), "credit": "0"},
        {"account": PAYROLL_LIAB, "debit": "0", "credit": str(t["withholding"] + t["employer_tax"] + t["net"])},
        {"account": DEDUCTIONS, "debit": "0", "credit": str(t["deductions"])},
    ]
    return _post(db, when, f"Payroll run {run.run_key}", spec, "post", run_id=run.id)


def pay_run(db: Session, run: DraftPayrollRun, when: date) -> DraftLedgerLink:
    if run.status != "paid":
        raise ValueError("Only a paid run posts its payment")
    net = _totals(db, run)["net"]
    spec = [{"account": PAYROLL_LIAB, "debit": str(net), "credit": "0"},
            {"account": CASH, "debit": "0", "credit": str(net)}]
    return _post(db, when, f"Net pay {run.run_key}", spec, "pay", run_id=run.id)


def reverse_run(db: Session, run: DraftPayrollRun, when: date) -> list[DraftLedgerLink]:
    """Reverse every posting this run made, by inverting the stored line specs. The originals stay."""
    out = []
    for link in db.query(DraftLedgerLink).filter_by(run_id=run.id).order_by(DraftLedgerLink.id).all():
        if link.kind not in ("post", "pay"):
            continue
        inverted = [{"account": s["account"], "debit": s["credit"], "credit": s["debit"]} for s in json.loads(link.spec)]
        out.append(_post(db, when, f"Reversal of {link.kind} {run.run_key}", inverted,
                         "reverse_" + link.kind, run_id=run.id))
    return out


def remit_filing(db: Session, filing: DraftFilingRecord, when: date) -> DraftLedgerLink:
    amount = str(Decimal(filing.amount))
    spec = [{"account": SALES_TAX, "debit": amount, "credit": "0"},
            {"account": CASH, "debit": "0", "credit": amount}]
    return _post(db, when, f"Sales tax remittance {filing.jurisdiction} {filing.period}", spec, "remit", filing_id=filing.id)


def direct_deposit_rows(db: Session, run: DraftPayrollRun) -> dict:
    """The direct-deposit instruction list for a paid run: one row per employee with that run's
    net pay (original lines only). Bank account numbers are not stored here; a bank file needs
    them from the employee's own bank record, which this draft does not have."""
    if run.status != "paid":
        raise ValueError("Direct deposit is built for a paid run")
    per: dict[int, Decimal] = {}
    for line in db.query(DraftPayrollLine).filter_by(run_id=run.id, reversal=False).all():
        per[line.employee_id] = per.get(line.employee_id, Decimal("0")) + Decimal(line.net)
    rows = [{"employee_id": eid, "amount": str(amt)} for eid, amt in sorted(per.items())]
    return {"rows": rows, "total": str(sum(per.values(), Decimal("0")))}


def _tax_owed(db: Session, run: DraftPayrollRun) -> Decimal:
    t = _totals(db, run)
    return t["withholding"] + t["employer_tax"]


def _tax_paid_on_run(db: Session, run: DraftPayrollRun) -> Decimal:
    paid = Decimal("0")
    for link in db.query(DraftLedgerLink).filter_by(run_id=run.id).all():
        if link.kind in ("tax_pay", "reverse_tax_pay"):
            for s in json.loads(link.spec):
                if s["account"] == PAYROLL_LIAB:
                    paid += Decimal(s["debit"]) - Decimal(s["credit"])
    return paid


def pay_tax(db: Session, run: DraftPayrollRun, when: date, amount) -> DraftLedgerLink:
    """Pay withholding and employer tax owed on a paid run to the tax agency: debit 2300, credit cash.
    The amount is the caller's payment and may not exceed what is still owed on the run."""
    if run.status != "paid":
        raise ValueError("Only a paid run's tax is paid")
    amt = Decimal(str(amount))
    if amt <= 0:
        raise ValueError("A tax payment is positive")
    remaining = _tax_owed(db, run) - _tax_paid_on_run(db, run)
    if amt > remaining:
        raise ValueError(f"Payment {amt} exceeds the {remaining} still owed on run {run.run_key}")
    spec = [{"account": PAYROLL_LIAB, "debit": str(amt), "credit": "0"},
            {"account": CASH, "debit": "0", "credit": str(amt)}]
    return _post(db, when, f"Payroll tax payment {run.run_key}", spec, "tax_pay", run_id=run.id)


def reverse_tax_payment(db: Session, link: DraftLedgerLink, when: date) -> DraftLedgerLink:
    if link.kind != "tax_pay":
        raise ValueError("Only a tax payment is reversed this way")
    inverted = [{"account": s["account"], "debit": s["credit"], "credit": s["debit"]} for s in json.loads(link.spec)]
    return _post(db, when, f"Reversal of tax payment {link.run_id}", inverted, "reverse_tax_pay", run_id=link.run_id)


def _tax_flows() -> dict:
    return {"2300": Decimal("0"), "1000": Decimal("0")}


def ledger_balance(db: Session, number: str) -> Decimal:
    acct = db.query(Account).filter(Account.account_number == number).one()
    db.expire_all()
    return sum((Decimal(str(l.debit or 0)) - Decimal(str(l.credit or 0)))
               for l in db.query(TransactionLine).filter(TransactionLine.account_id == acct.id).all())


def expected_from_store(db: Session) -> dict[str, Decimal]:
    """What the ledger must hold, from the payroll lines and their run status.
    Every line (originals and reversal lines) counts; a superseded run's lines net to zero.
    Net pay is cash out and a liability cleared only for runs that are paid."""
    gross = er = wh = ded = net_all = net_paid = Decimal("0")
    for line in db.query(DraftPayrollLine).all():
        gross += Decimal(line.gross)
        er += Decimal(line.employer_tax)
        wh += Decimal(line.withholding)
        ded += Decimal(line.deductions)
        net_all += Decimal(line.net)
        run = db.get(DraftPayrollRun, line.run_id)
        if run.status == "paid":
            net_paid += Decimal(line.net)
    remitted = Decimal("0")
    for link in db.query(DraftLedgerLink).filter_by(kind="remit").all():
        remitted += Decimal(json.loads(link.spec)[0]["debit"])
    tax = _tax_flows()
    for link in db.query(DraftLedgerLink).filter(DraftLedgerLink.kind.in_(["tax_pay", "reverse_tax_pay"])).all():
        for s in json.loads(link.spec):
            if s["account"] in tax:
                tax[s["account"]] += Decimal(s["debit"]) - Decimal(s["credit"])
    return {
        WAGES: gross,
        ER_TAX: er,
        PAYROLL_LIAB: -(wh + er + net_all) + net_paid + tax["2300"],
        DEDUCTIONS: -ded,
        CASH: -net_paid - remitted + tax["1000"],
        SALES_TAX: remitted,
    }


def reconcile(db: Session, filings: list[DraftFilingRecord] | None = None) -> dict:
    exp = expected_from_store(db)
    diffs = {}
    for acct, want in exp.items():
        got = ledger_balance(db, acct)
        if got != want:
            diffs[acct] = {"ledger": got, "expected": want}
    for run in db.query(DraftPayrollRun).filter_by(status="paid").all():
        dd = Decimal(direct_deposit_rows(db, run)["total"])
        net = _totals(db, run)["net"]
        if dd != net:
            diffs[f"direct_deposit:{run.run_key}"] = {"ledger": dd, "expected": net}
    return {"matches": not diffs, "differences": diffs}
