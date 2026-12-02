"""Reviewed lender-statement amounts, never guessed interest or principal."""

from datetime import date
from decimal import Decimal
from typing import Annotated

from pydantic import Field, StrictInt

from app.schemas.common import BIGINT_MAX, MAX_LINE_AMOUNT, StrictModel

AccountId = Annotated[StrictInt, Field(gt=0, le=BIGINT_MAX)]
Money = Annotated[
    Decimal, Field(ge=0, le=MAX_LINE_AMOUNT, max_digits=15, decimal_places=2)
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
