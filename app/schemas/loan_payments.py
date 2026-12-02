"""Reviewed lender-statement amounts, never guessed interest or principal."""

from datetime import date
from decimal import Decimal
import re
from typing import Annotated

from pydantic import BeforeValidator, Field, StrictInt

from app.schemas.common import BIGINT_MAX, MAX_LINE_AMOUNT, StrictModel

AccountId = Annotated[StrictInt, Field(gt=0, le=BIGINT_MAX)]


def exact_loan_money(value):
    """Reject subcent input before Decimal context normalization can round it.

    JSON clients use decimal strings or whole integers, as the bank UI does.
    Never accept a binary float for a reviewed posting amount.
    """
    if isinstance(value, Decimal):
        if not value.is_finite() or value < 0 or value > MAX_LINE_AMOUNT:
            raise ValueError("Use a nonnegative amount within the ledger limit.")
        sign, digits, exponent = value.as_tuple()
        if exponent < -2 and any(digits[max(0, len(digits) + exponent + 2):]):
            raise ValueError("Loan payment amounts must be exact cents.")
        return value.quantize(Decimal("0.01"))
    if type(value) is int:
        if value < 0 or value > int(MAX_LINE_AMOUNT):
            raise ValueError("Use a nonnegative amount within the ledger limit.")
        return Decimal(value)
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,13}(?:\.[0-9]{1,2})?", value):
        raise ValueError("Use a nonnegative decimal amount with at most two decimal places.")
    return Decimal(value)


Money = Annotated[
    Decimal, BeforeValidator(exact_loan_money),
    Field(ge=0, le=MAX_LINE_AMOUNT, max_digits=15, decimal_places=2)
]


class LoanPaymentAllocation(StrictModel):
    # The source the operator reviewed. A changed source must be reviewed again.
    account_id: AccountId
    statement_date: date
    payment_amount: Money = Field(gt=0)
    principal_account_id: AccountId
    interest_account_id: AccountId | None = None
    interest_amount: Money = Decimal("0.00")
    fee_account_id: AccountId | None = None
    fee_amount: Money = Decimal("0.00")
    escrow_account_id: AccountId | None = None
    escrow_amount: Money = Decimal("0.00")
    class_id: AccountId | None = None
    job_id: AccountId | None = None
    customer_id: AccountId | None = None
    vendor_id: AccountId | None = None
    payee: str | None = Field(default=None, max_length=500)
    memo: str | None = Field(default=None, max_length=2000)
