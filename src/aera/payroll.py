"""Gross-to-net paycheck arithmetic and its balanced journal proposal.
No withholding rule is built in: withholdings and deductions are inputs from sourced tables."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

CENT = Decimal("0.01")


class PayrollError(ValueError):
    pass


@dataclass(frozen=True)
class Paycheck:
    employee_id: str
    pay_date: str
    regular_pay: Decimal
    overtime_pay: Decimal
    gross: Decimal
    withholdings: dict
    deductions: dict
    net: Decimal


@dataclass(frozen=True)
class JournalLine:
    account: str
    amount: Decimal  # debit positive, credit negative


def _dec(value, name, minimum=Decimal("0")):
    if not isinstance(value, Decimal) or not value.is_finite() or value < minimum:
        raise PayrollError(f"{name} must be a finite Decimal >= {minimum}")
    return value


def _round(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def compute_paycheck(employee_id, pay_date, hours, hourly_rate, overtime_threshold, overtime_multiplier,
                     withholdings, deductions):
    hours, rate = _dec(hours, "hours"), _dec(hourly_rate, "hourly_rate")
    threshold = _dec(overtime_threshold, "overtime_threshold")
    multiplier = _dec(overtime_multiplier, "overtime_multiplier", Decimal("1"))
    for group, name in ((withholdings, "withholding"), (deductions, "deduction")):
        for label, amount in group.items():
            _dec(amount, f"{name} {label!r}")
    regular_hours = min(hours, threshold)
    overtime_hours = max(hours - threshold, Decimal("0"))
    regular, overtime = _round(regular_hours * rate), _round(overtime_hours * rate * multiplier)
    gross = regular + overtime
    taken = sum(withholdings.values(), Decimal("0")) + sum(deductions.values(), Decimal("0"))
    if taken > gross:
        raise PayrollError("withholdings and deductions exceed gross pay")
    return Paycheck(employee_id, pay_date, regular, overtime, gross, dict(withholdings), dict(deductions), gross - taken)


def payroll_journal(paycheck):
    """Proposed entry: wages expense against each liability and net pay payable. Must pass the common boundary."""
    lines = [JournalLine("Wages Expense", paycheck.gross)]
    for label, amount in paycheck.withholdings.items():
        lines.append(JournalLine(f"Payroll Liability: {label}", -amount))
    for label, amount in paycheck.deductions.items():
        lines.append(JournalLine(f"Payroll Liability: {label}", -amount))
    lines.append(JournalLine("Net Pay Payable", -paycheck.net))
    return tuple(lines)


class PayrollRun:
    """draft -> approved -> paid. Approval needs a named approver who is not the preparer."""

    def __init__(self, run_id, paycheck, prepared_by="", status="draft", approved_by="", paid_by=""):
        self.run_id, self.paycheck, self.prepared_by = run_id, paycheck, prepared_by
        self.status, self.approved_by, self.paid_by = status, approved_by, paid_by

    def _copy(self, **changes):
        fields = dict(run_id=self.run_id, paycheck=self.paycheck, prepared_by=self.prepared_by,
                      status=self.status, approved_by=self.approved_by, paid_by=self.paid_by)
        fields.update(changes)
        return PayrollRun(**fields)

    def approve(self, by):
        if self.status != "draft":
            raise PayrollError(f"cannot approve a {self.status} run")
        if not by or not by.strip():
            raise PayrollError("approval requires a named approver")
        if by == self.prepared_by:
            raise PayrollError("the preparer cannot approve their own payroll run")
        return self._copy(status="approved", approved_by=by)

    def mark_paid(self, by):
        if self.status != "approved":
            raise PayrollError("only an approved run can be paid")
        if not by or not by.strip():
            raise PayrollError("payment requires a named actor")
        return self._copy(status="paid", paid_by=by)


@dataclass(frozen=True)
class Reversal:
    original_run_id: str
    reason: str
    lines: tuple


def reverse_paycheck(original_lines, original_run_id, reason):
    """Correction by reversal: every line negated and linked to the original; the original is untouched."""
    if not reason or not reason.strip():
        raise PayrollError("a reversal requires a reason")
    return Reversal(original_run_id, reason, tuple(JournalLine(l.account, -l.amount) for l in original_lines))


class DepositError(PayrollError):
    pass


@dataclass(frozen=True)
class DepositSplit:
    account_id: str
    amount: Decimal


def _exact(value, name):
    if not isinstance(value, Decimal) or not value.is_finite():
        raise DepositError(f"{name} must be a finite Decimal")
    return value


def validate_deposit_splits(net_pay, splits):
    """Caller-supplied direct-deposit split. Each amount is positive, accounts are distinct and the total must equal net pay exactly."""
    net_pay = _exact(net_pay, "net_pay")
    if net_pay <= 0:
        raise DepositError("net_pay must be positive")
    if not splits:
        raise DepositError("at least one direct-deposit split is required")
    seen = set()
    result = []
    for account_id, amount in splits:
        if not account_id:
            raise DepositError("split account is required")
        if account_id in seen:
            raise DepositError(f"duplicate destination account {account_id}")
        seen.add(account_id)
        amount = _exact(amount, "split amount")
        if amount <= 0:
            raise DepositError("split amounts must be positive")
        result.append(DepositSplit(account_id, amount))
    total = sum((s.amount for s in result), Decimal("0"))
    if total != net_pay:
        raise DepositError(f"splits total {total} does not equal net pay {net_pay}")
    return tuple(result)


@dataclass(frozen=True)
class LiabilityPayment:
    liability_id: str
    paid_on: date
    amount: Decimal
    reference: str

    def __post_init__(self):
        _exact(self.amount, "payment amount")
        if self.amount <= 0:
            raise DepositError("payment amount must be positive")
        if not self.reference:
            raise DepositError("payment reference is required")


def payroll_cost_view(gross, tax_year, prior_ss_wages, prior_medicare_wages, prior_futa_wages,
                      income_tax_withholding, other_deductions):
    """One paycheck through a DRAFT tax table. Management view = what the business pays;
    tax view = what is withheld from employees and remitted. Income-tax withholding is a
    caller input because the percentage-method table is not sourced (see tax_rules.py)."""
    from aera.tax_rules import MISSING, TaxRulesError, get_year
    table = get_year(tax_year)
    if income_tax_withholding is None or income_tax_withholding is MISSING:
        raise TaxRulesError("income-tax withholding must be supplied by the caller; percentage method is not sourced")
    if table.futa_net_rate is MISSING:
        futa_rate, futa_credit_applied = table.futa_gross_rate, False
    else:
        futa_rate, futa_credit_applied = table.futa_net_rate, True
    gross = _dec(gross, "gross")
    prior_ss = _dec(prior_ss_wages, "prior_ss_wages")
    prior_med = _dec(prior_medicare_wages, "prior_medicare_wages")
    prior_futa = _dec(prior_futa_wages, "prior_futa_wages")
    income_tax = _dec(income_tax_withholding, "income_tax_withholding")
    other = _dec(other_deductions, "other_deductions")

    ss_taxable = max(Decimal("0"), min(gross, table.ss_wage_base - prior_ss))
    ss_employee = _round(ss_taxable * table.ss_rate_employee)
    ss_employer = _round(ss_taxable * table.ss_rate_employer)
    medicare_employee = _round(gross * table.medicare_rate)
    medicare_employer = _round(gross * table.medicare_rate)
    threshold = table.additional_medicare_threshold
    above_now = max(Decimal("0"), (prior_med + gross) - threshold) - max(Decimal("0"), prior_med - threshold)
    additional_medicare = _round(above_now * table.additional_medicare_rate)
    futa_taxable = max(Decimal("0"), min(gross, table.futa_wage_base - prior_futa))
    futa_employer = _round(futa_taxable * futa_rate)

    employee_withholdings = income_tax + ss_employee + medicare_employee + additional_medicare
    employer_fica = ss_employer + medicare_employer
    net_pay = gross - employee_withholdings - other
    if net_pay < 0:
        raise PayrollError("withholdings and deductions exceed gross pay")
    employer_taxes = employer_fica + futa_employer
    return {
        "tax_year": tax_year,
        "status": table.status,
        "ss_employee": ss_employee,
        "ss_employer": ss_employer,
        "medicare_employee": medicare_employee,
        "medicare_employer": medicare_employer,
        "additional_medicare_employee": additional_medicare,
        "futa_employer": futa_employer,
        "futa_rate_used": futa_rate,
        "futa_credit_applied": futa_credit_applied,
        "net_pay": net_pay,
        "management": {
            "gross": gross,
            "employer_taxes": employer_taxes,
            "total_employer_cost": gross + employer_taxes,
        },
        "tax": {
            "employee_withholdings": employee_withholdings,
            "employer_fica": employer_fica,
            "futa": futa_employer,
            "remittance_total": employee_withholdings + employer_taxes,
        },
    }
