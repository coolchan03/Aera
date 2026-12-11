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
    return {
        WAGES: gross,
        ER_TAX: er,
        PAYROLL_LIAB: -(wh + er + net_all) + net_paid,
        DEDUCTIONS: -ded,
        CASH: -net_paid - remitted,
        SALES_TAX: remitted,
    }


def reconcile(db: Session, filings: list[DraftFilingRecord] | None = None) -> dict:
    exp = expected_from_store(db)
    diffs = {}
    for acct, want in exp.items():
        got = ledger_balance(db, acct)
        if got != want:
            diffs[acct] = {"ledger": got, "expected": want}
    return {"matches": not diffs, "differences": diffs}
