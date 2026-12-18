"""Payroll master and record types. Amounts are caller-supplied exact Decimals.

Withholding and employer-tax computation is NOT here (no sourced tables). The journal check
validates balance and exact units only; any posting is reported as pending native.
"""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from aera.validation import ValidationError, validate_split_values

PAYROLL_FRACTION = 100  # USD, the only currency the native foundation supports
EMPLOYEE_STATUSES = ("active", "inactive")
EARNING_KINDS = ("regular", "overtime", "benefit_employer", "deduction_employee")


class PayrollRecordError(ValueError):
    pass


def _exact(value, name):
    if not isinstance(value, Decimal) or not value.is_finite():
        raise PayrollRecordError(f"{name} must be a finite Decimal")
    return value


@dataclass(frozen=True)
class Employee:
    employee_id: str
    name: str
    start_date: date
    status: str

    def __post_init__(self):
        if not self.employee_id or not self.name:
            raise PayrollRecordError("employee_id and name are required")
        if not isinstance(self.start_date, date):
            raise PayrollRecordError("start_date must be a date")
        if self.status not in EMPLOYEE_STATUSES:
            raise PayrollRecordError(f"unknown status {self.status!r}")


@dataclass(frozen=True)
class EarningLine:
    kind: str
    amount: Decimal

    def __post_init__(self):
        _exact(self.amount, "line amount")
        if self.kind not in EARNING_KINDS:
            raise PayrollRecordError(f"unknown line kind {self.kind!r}")


@dataclass(frozen=True)
class LiabilityRecord:
    liability_id: str
    description: str
    amount: Decimal
    due_on: date

    def __post_init__(self):
        _exact(self.amount, "liability amount")
        if self.amount <= 0:
            raise PayrollRecordError("liability amount must be positive")
        if not self.description:
            raise PayrollRecordError("description is required")


@dataclass(frozen=True)
class JournalCheck:
    balanced: bool
    posting_status: str


def validate_payroll_journal(lines):
    """lines: (account, signed Decimal amount). Delegates to the common posting rule
    (aera.validation.validate_split_values): exact format, currency precision, no zero splits,
    exact zero sum. Rejections are re-raised as PayrollRecordError."""
    if not lines:
        raise PayrollRecordError("journal has no lines")
    values = [format(_exact(amount, f"amount on {account}"), "f") for account, amount in lines]
    try:
        validate_split_values(values, PAYROLL_FRACTION)
    except ValidationError as error:
        raise PayrollRecordError("payroll journal rejected: " + str(error)) from error
    return JournalCheck(True, "pending native")
