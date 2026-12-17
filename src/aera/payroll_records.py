"""Payroll master and record types. Amounts are caller-supplied exact Decimals.

Withholding and employer-tax computation is NOT here (no sourced tables). The journal check
validates balance and exact units only; any posting is reported as pending native.
"""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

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
    """lines: (account, signed_amount). Exact sum must be zero; zero-only journals are rejected."""
    if not lines:
        raise PayrollRecordError("journal has no lines")
    total = Decimal("0")
    nonzero = False
    for account, amount in lines:
        _exact(amount, f"amount on {account}")
        if amount != 0:
            nonzero = True
        total += amount
    if not nonzero:
        raise PayrollRecordError("journal has no non-zero lines")
    if total != 0:
        raise PayrollRecordError(f"journal does not balance by {total}")
    return JournalCheck(True, "pending native")
