"""Strict, bounded loan planning metadata and lender-statement inputs."""
from typing import Annotated
from uuid import UUID

from pydantic import Field, StrictBool, StrictInt, StringConstraints, model_validator

from app.schemas.common import StrictModel
from app.schemas.loan_planning import CalendarDate, LoanPlanRequest, Money

Revision = Annotated[StrictInt, Field(ge=1, le=2147483647)]
AccountId = Annotated[StrictInt, Field(gt=0, le=2147483647)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
Reference = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=250)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class ProfileTerms(StrictModel):
    name: Name
    lender: ShortText = ""
    original_principal: Money | None = Field(default=None, gt=0)
    commencement_date: CalendarDate | None = None
    principal_account_id: AccountId | None = None
    dedicated_account_confirmed: StrictBool = False
    notes: Note = ""
    terms: LoanPlanRequest

    @model_validator(mode="after")
    def check_profile(self):
        if self.commencement_date and self.commencement_date > self.terms.balance_date:
            raise ValueError("Loan commencement cannot follow the opening balance date.")
        if (self.principal_account_id is not None) != self.dedicated_account_confirmed:
            raise ValueError("Confirm that the selected liability account is dedicated to this loan, or leave it unlinked.")
        return self


class ProfileCreate(ProfileTerms):
    record_id: UUID


class ProfileUpdate(ProfileTerms):
    revision: Revision
    reason: Reason


class ProfileArchive(StrictModel):
    revision: Revision
    reason: Reason


class StatementCheckCreate(StrictModel):
    record_id: UUID
    revision: Revision
    statement_date: CalendarDate
    lender_principal: Money
    reference: Reference
    note: Note = ""


class BankPaymentProposal(StrictModel):
    """An exact saved schedule installment and an existing bank-feed row."""
    revision: Revision
    period: Annotated[StrictInt, Field(ge=1, le=600)]
    statement_line_id: AccountId
