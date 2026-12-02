"""A loan payment is one ordinary split bank entry in the existing ledger.

The lender's interest, fee and escrow figures are supplied by the operator.
The exact remainder reduces loan principal. This module validates and prepares
that existing posting shape; it owns no balances, schedules or posting engine.
"""

from dataclasses import dataclass

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.accounts import Account, AccountType
from app.models.banking import BankAccount, BankTransaction
from app.models.contacts import Customer, Vendor
from app.schemas.loan_payments import LoanPaymentAllocation
from app.services import bank_matching
from app.services.accounting import _q
from app.services.control_accounts import is_control
from app.services.dimensions import require_dimensions

COMPONENTS = {
    "principal": ("Loan principal", AccountType.LIABILITY),
    "interest": ("Loan interest", AccountType.EXPENSE),
    "fee": ("Loan fee", AccountType.EXPENSE),
    "escrow": ("Loan escrow", AccountType.ASSET),
}


def eligible(account: Account | None, component: str) -> bool:
    if (
        account is None
        or not account.is_active
        or account.bank_kind
        or account.account_type != COMPONENTS[component][1]
    ):
        return False
    # Keep subledger/control balances out of principal and escrow selections.
    return component not in ("principal", "escrow") or not is_control(
        account.account_number, account.account_type
    )


def account_choices(db: Session) -> dict:
    rows = (
        db.query(Account)
        .filter(Account.is_active.is_(True))
        .order_by(Account.account_number, Account.name, Account.id)
        .all()
    )

    def choices(component):
        return [
            {"id": a.id, "name": a.name, "account_number": a.account_number}
            for a in rows
            if eligible(a, component)
        ]

    return {
        "principal_accounts": choices("principal"),
        "expense_accounts": choices("interest"),
        "escrow_accounts": choices("escrow"),
    }


@dataclass
class PreparedLoanPayment:
    preview: dict
    splits: list
    picks: dict


def prepare(
    db: Session,
    bt: BankTransaction,
    data: LoanPaymentAllocation,
    *,
    lock_accounts: bool = False,
) -> PreparedLoanPayment:
    """Validate current source and account roles; prepare, but never post.

    Record callers already hold the statement lock. Account locks keep the
    selected account types/active flags stable through posting. Preview callers
    take no locks and create no reservations or records.
    """
    if bt.transaction_id or bt.transaction_line_id or bt.match_status != "unmatched":
        raise HTTPException(
            status_code=409,
            detail="This statement line is no longer awaiting review. Refresh the bank review list.",
        )
    if not bt.amount or bt.amount >= 0:
        raise HTTPException(
            status_code=422, detail="A loan payment must be a bank withdrawal."
        )
    feed_query = db.query(BankAccount).filter(BankAccount.id == bt.bank_account_id)
    if lock_accounts:
        feed_query = feed_query.with_for_update().populate_existing()
    feed = feed_query.first()
    if not feed or not feed.is_active or not feed.account_id:
        raise HTTPException(
            status_code=422, detail="Use an active feed linked to a bank account."
        )
    if (
        feed.account_id != data.account_id
        or bt.date != data.statement_date
        or -bt.amount != data.payment_amount
    ):
        raise HTTPException(
            status_code=409,
            detail="The statement date, amount or bank account changed. Refresh and review this payment again.",
        )

    ids = {data.account_id, data.principal_account_id}
    ids.update(
        account_id
        for account_id in (
            data.interest_account_id,
            data.fee_account_id,
            data.escrow_account_id,
        )
        if account_id is not None
    )
    query = db.query(Account).filter(Account.id.in_(ids)).order_by(Account.id)
    if lock_accounts:
        query = query.with_for_update().populate_existing()
    accounts = {a.id: a for a in query.all()}
    bank = accounts.get(data.account_id)
    if (
        not bank
        or not bank.is_active
        or bank.bank_kind != "bank"
        or bank.account_type != AccountType.ASSET
    ):
        raise HTTPException(
            status_code=422, detail="Pay the loan from an active bank asset account."
        )

    amounts = {
        "interest": _q(data.interest_amount),
        "fee": _q(data.fee_amount),
        "escrow": _q(data.escrow_amount),
    }
    principal = _q(data.payment_amount - sum(amounts.values()))
    if principal < 0:
        raise HTTPException(
            status_code=422,
            detail="Interest, fees and escrow exceed the bank payment. Check the lender statement.",
        )
    amounts["principal"] = principal

    # Split postings do not inherit saved review picks in bank_matching.add.
    # Carry those existing picks explicitly without inventing dimensions.
    picks = {
        field: (
            getattr(data, field)
            if field in data.model_fields_set
            else getattr(bt, column)
        )
        for field, column in bank_matching.PICKS.items()
    }
    require_dimensions(db, picks["class_id"], picks["job_id"], picks["customer_id"])
    for field, model, label in (
        ("customer_id", Customer, "Customer"),
        ("vendor_id", Vendor, "Vendor"),
    ):
        if picks[field] is not None:
            contact = db.get(model, picks[field])
            if contact is None or not contact.is_active:
                raise HTTPException(
                    status_code=422, detail=f"{label} must exist and be active."
                )
    dims = {key: picks[key] for key in ("class_id", "job_id", "customer_id")}
    allocations, splits = [], []
    for component, (label, kind) in COMPONENTS.items():
        account_id = getattr(data, f"{component}_account_id")
        amount = amounts[component]
        if account_id is None and amount == 0:
            continue
        account = accounts.get(account_id)
        if not eligible(account, component):
            qualifier = ", non-control" if component in ("principal", "escrow") else ""
            raise HTTPException(
                status_code=422,
                detail=f"{label} requires an active, non-bank{qualifier} {kind.value} account. Choose an account for this component.",
            )
        if amount == 0:
            continue
        allocations.append(
            {
                "component": component,
                "label": label,
                "account_id": account.id,
                "account_name": account.name,
                "amount": format(amount, ".2f"),
            }
        )
        splits.append((account, -amount, label, dict(dims)))
    preview = {
        "statement_id": bt.id,
        "account_id": bank.id,
        "account_name": bank.name,
        "statement_date": bt.date.isoformat(),
        "payment_amount": format(data.payment_amount, ".2f"),
        **{f"{key}_amount": format(value, ".2f") for key, value in amounts.items()},
        "allocations": allocations,
    }
    return PreparedLoanPayment(preview, splits, picks)
