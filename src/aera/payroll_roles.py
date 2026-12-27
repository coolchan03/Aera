"""Payroll journal account roles (pure, no storage imports). Keys match payroll_v1.journal_for_run."""
from dataclasses import dataclass


@dataclass(frozen=True)
class PayrollRole:
    key: str
    label: str
    allowed_types: tuple
    create_type: str
    default_name: str
    required: bool = True  # an optional role falls back to the account named in journal_for_run


PAYROLL_ROLES = (
    PayrollRole("wages", "Gross wages expense", ("EXPENSE",), "EXPENSE", "Payroll Gross Wages"),
    PayrollRole("employer_tax", "Employer payroll tax expense", ("EXPENSE",), "EXPENSE",
                "Payroll Employer Taxes Expense"),
    PayrollRole("withholding", "Federal income tax withholding payable", ("LIABILITY", "PAYABLE"),
                "LIABILITY", "Payroll Federal Income Tax Withheld"),
    PayrollRole("state_withholding", "State income tax withholding payable (optional)", ("LIABILITY", "PAYABLE"),
                "LIABILITY", "Payroll State Income Tax Withheld", required=False),
    PayrollRole("medicare", "Medicare payable (optional, apart from Social Security)", ("LIABILITY", "PAYABLE"),
                "LIABILITY", "Payroll Medicare Payable", required=False),
    PayrollRole("fica", "Social Security and Medicare payable", ("LIABILITY", "PAYABLE"), "LIABILITY",
                "Payroll Social Security and Medicare Payable"),
    PayrollRole("futa", "FUTA payable", ("LIABILITY", "PAYABLE"), "LIABILITY", "Payroll FUTA Payable"),
    PayrollRole("suta", "State unemployment tax payable", ("LIABILITY", "PAYABLE"), "LIABILITY",
                "Payroll State Unemployment Payable"),
    PayrollRole("deductions", "Deductions and benefits payable", ("LIABILITY", "PAYABLE"), "LIABILITY",
                "Payroll Employee Deductions Payable"),
    PayrollRole("benefits", "Employer benefits expense", ("EXPENSE",), "EXPENSE", "Payroll Employer Benefits Expense"),
    PayrollRole("net_pay", "Net pay (bank or clearing)", ("BANK", "CASH", "ASSET"), "ASSET",
                "Payroll Net Pay Clearing"),
)

ROLE_KEYS = tuple(role.key for role in PAYROLL_ROLES)


def role_by_key(key):
    for role in PAYROLL_ROLES:
        if role.key == key:
            return role
    raise ValueError(f"unknown payroll role {key!r}")
