"""Deterministic payroll calculation records; statutory rules are explicit inputs."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from types import MappingProxyType


class PayrollError(ValueError):
    pass


def _money(value, label):
    if not isinstance(value, str):
        raise PayrollError(f"{label} must be an exact decimal string.")
    try:
        number = Decimal(value)
    except InvalidOperation as error:
        raise PayrollError(f"{label} is invalid.") from error
    if not number.is_finite() or number < 0:
        raise PayrollError(f"{label} must be nonnegative and finite.")
    return number


def _format(number):
    return format(number, "f")


@dataclass(frozen=True)
class PayrollResult:
    employee_id: str
    pay_date: date
    gross: str
    deductions: MappingProxyType
    employer_liabilities: MappingProxyType
    net: str
    rule_id: str


@dataclass(frozen=True)
class PayrollRun:
    run_id: str
    employee_id: str
    gross: str
    net: str
    rule_id: str
    corrects_run_id: str | None = None


class PayrollRunBook:
    def __init__(self):
        self._runs = {}

    def record(self, run_id, employee_id, gross, net, rule_id, corrects_run_id=None):
        if not all(isinstance(value, str) and value.strip() for value in (run_id, employee_id, rule_id)):
            raise PayrollError("Payroll run identifiers and rule ID are required.")
        _money(gross, "Gross pay")
        _money(net, "Net pay")
        if run_id in self._runs:
            raise PayrollError("Payroll run ID already exists.")
        run = PayrollRun(run_id.strip(), employee_id.strip(), gross, net, rule_id.strip(), corrects_run_id)
        self._runs[run.run_id] = run
        return run

    def get(self, run_id):
        if run_id not in self._runs:
            raise PayrollError("Payroll run was not found.")
        return self._runs[run_id]

    def correct(self, original_run_id, run_id, gross, net, rule_id):
        self.get(original_run_id)
        return self.record(run_id, self.get(original_run_id).employee_id, gross, net, rule_id, original_run_id)


class PayrollCalculator:
    def runs(self):
        return PayrollRunBook()

    def calculate(self, *, employee_id, pay_date, gross, deductions,
                  employer_liabilities, rule_id):
        if not isinstance(employee_id, str) or not employee_id.strip():
            raise PayrollError("Employee ID is required.")
        if not isinstance(pay_date, date):
            raise PayrollError("Pay date is required.")
        if not isinstance(rule_id, str) or not rule_id.strip():
            raise PayrollError("An effective payroll rule ID is required.")
        if not isinstance(deductions, dict) or not isinstance(employer_liabilities, dict):
            raise PayrollError("Payroll deductions and liabilities must be mappings.")
        gross_value = _money(gross, "Gross pay")
        deduction_values = {name: _money(value, f"Deduction {name}")
                            for name, value in deductions.items()}
        liability_values = {name: _money(value, f"Liability {name}")
                            for name, value in employer_liabilities.items()}
        total_deductions = sum(deduction_values.values(), Decimal("0"))
        if total_deductions > gross_value:
            raise PayrollError("Deductions cannot exceed gross pay.")
        return PayrollResult(employee_id.strip(), pay_date, _format(gross_value),
                             MappingProxyType({k: _format(v) for k, v in deduction_values.items()}),
                             MappingProxyType({k: _format(v) for k, v in liability_values.items()}),
                             _format(gross_value - total_deductions), rule_id.strip())
