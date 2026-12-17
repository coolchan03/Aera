"""State income tax withholding from a sourced, dated percentage-method table.

States publish withholding as annualized percentage methods that differ in
detail. This engine covers the common shape and refuses anything else:

1. annual wages = taxable wages for the period x pay periods per year;
2. subtract the filing status's standard deduction and the allowance
   deduction for each allowance claimed (never below zero);
3. apply the filing status's annual brackets;
4. subtract the allowance credit for each allowance claimed (never below zero);
5. divide by pay periods, round to cents half up, then add any extra amount
   the employee asked for on the state certificate.

No table ships with Aera. Each table must name the agency publication it was
taken from, the jurisdiction and the dates it covers, so a payroll run can keep
the source of its state withholding. A jurisdiction, date, filing status or
pay frequency the table does not cover is refused rather than guessed.
"""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from types import MappingProxyType


class StateWithholdingError(ValueError):
    """State withholding inputs Aera cannot compute without guessing."""


_CENT = Decimal("0.01")
_PERIODS = MappingProxyType({"semiannual": 2, "quarterly": 4, "monthly": 12,
                             "semimonthly": 24, "biweekly": 26, "weekly": 52,
                             "daily": 260})


def _decimal(value, label, *, allow_zero=True):
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise StateWithholdingError(f"{label} must be a decimal amount given as text.")
    try:
        number = Decimal(value)
    except (InvalidOperation, ValueError) as error:
        raise StateWithholdingError(f"{label} must be a decimal amount.") from error
    if not number.is_finite() or number < 0 or (number == 0 and not allow_zero):
        raise StateWithholdingError(f"{label} must be a finite amount that is not negative.")
    return number


def _text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise StateWithholdingError(f"{label} is required.")
    return value.strip()


@dataclass(frozen=True)
class StateWithholdingTable:
    """One state's annual percentage method for a date range."""
    jurisdiction: str
    source_id: str
    title: str
    effective_from: date
    effective_to: date
    standard_deduction: MappingProxyType
    allowance_deduction: Decimal
    allowance_credit: Decimal
    brackets: MappingProxyType
    pay_frequencies: tuple

    @classmethod
    def from_mapping(cls, data):
        """Build a checked table from plain data (for example a JSON file)."""
        allowed = {"jurisdiction", "source_id", "title", "effective_from", "effective_to",
                   "standard_deduction", "allowance_deduction", "allowance_credit",
                   "brackets", "pay_frequencies"}
        if not isinstance(data, dict) or set(data) != allowed:
            raise StateWithholdingError(
                "A state withholding table needs exactly: " + ", ".join(sorted(allowed)) + ".")
        jurisdiction = _text(data["jurisdiction"], "Jurisdiction")
        source_id = _text(data["source_id"], "Table source")
        title = _text(data["title"], "Table title")
        try:
            start = date.fromisoformat(data["effective_from"])
            end = date.fromisoformat(data["effective_to"])
        except (TypeError, ValueError) as error:
            raise StateWithholdingError("Table dates must be ISO calendar dates.") from error
        if start > end:
            raise StateWithholdingError("Table dates must run in order.")
        if not isinstance(data["brackets"], dict) or not data["brackets"]:
            raise StateWithholdingError("Brackets are needed for at least one filing status.")
        if not isinstance(data["standard_deduction"], dict):
            raise StateWithholdingError(
                "Every filing status needs both a standard deduction and brackets.")

        def by_status(mapping):
            named = {}
            for status, value in mapping.items():
                key = _text(status, "Filing status")
                if key in named:
                    raise StateWithholdingError(f"Filing status {key!r} is given twice.")
                named[key] = value
            return named
        deductions, bracket_rows = by_status(data["standard_deduction"]), by_status(data["brackets"])
        if set(deductions) != set(bracket_rows):
            raise StateWithholdingError(
                "Every filing status needs both a standard deduction and brackets.")
        standard, brackets = {}, {}
        for status, rows in bracket_rows.items():
            standard[status] = _decimal(deductions[status], f"Standard deduction for {status}")
            if not isinstance(rows, (list, tuple)) or not rows:
                raise StateWithholdingError(f"Brackets for {status} are required.")
            checked = []
            for row in rows:
                if not isinstance(row, (list, tuple)) or len(row) != 2:
                    raise StateWithholdingError(
                        "Each bracket is [annual income at least, percent].")
                floor = _decimal(row[0], "Bracket start")
                rate = _decimal(row[1], "Bracket percent")
                if rate > 100:
                    raise StateWithholdingError("A bracket percent cannot exceed 100.")
                checked.append((floor, rate))
            if checked[0][0] != 0 or any(b[0] <= a[0] for a, b in zip(checked, checked[1:])):
                raise StateWithholdingError(
                    f"Brackets for {status} must start at 0 and rise strictly.")
            brackets[status] = tuple(checked)
        frequencies = data["pay_frequencies"]
        if (not isinstance(frequencies, (list, tuple)) or not frequencies or
                any(not isinstance(item, str) or item not in _PERIODS for item in frequencies) or
                len(set(frequencies)) != len(frequencies)):
            raise StateWithholdingError(
                "Pay frequencies must be distinct names from: " + ", ".join(_PERIODS) + ".")
        return cls(jurisdiction, source_id, title, start, end,
                   MappingProxyType(standard),
                   _decimal(data["allowance_deduction"], "Allowance deduction"),
                   _decimal(data["allowance_credit"], "Allowance credit"),
                   MappingProxyType(brackets), tuple(frequencies))


@dataclass(frozen=True)
class StateCertificate:
    """The employee's state withholding certificate as filed."""
    jurisdiction: str
    filing_status: str
    allowances: int = 0
    extra_withholding: str = "0"
    exempt: bool = False


def _table_is_checked(table):
    """A table built directly, not through from_mapping, must still hold the
    checked shapes, or the arithmetic below could fail in odd ways."""
    try:
        return (isinstance(table.jurisdiction, str) and isinstance(table.source_id, str)
                and type(table.effective_from) is date and type(table.effective_to) is date
                and isinstance(table.allowance_deduction, Decimal)
                and isinstance(table.allowance_credit, Decimal)
                and set(table.standard_deduction) == set(table.brackets)
                and all(isinstance(value, Decimal) for value in table.standard_deduction.values())
                and all(isinstance(rows, tuple) and rows and rows[0][0] == 0 and all(
                    isinstance(row, tuple) and len(row) == 2 and all(isinstance(part, Decimal)
                                                                     for part in row)
                    for row in rows) for rows in table.brackets.values())
                and all(isinstance(item, str) and item in _PERIODS for item in table.pay_frequencies))
    except (AttributeError, TypeError, IndexError):
        return False


def _tax(brackets, income):
    tax = Decimal("0")
    for index, (floor, rate) in enumerate(brackets):
        if income <= floor:
            break
        ceiling = brackets[index + 1][0] if index + 1 < len(brackets) else None
        top = income if ceiling is None else min(income, ceiling)
        tax += (top - floor) * rate / 100
    return tax


def state_income_tax_withholding(*, taxable_wages, pay_frequency, certificate, pay_date, table):
    """Return the withholding for one pay period, with its source."""
    if not isinstance(table, StateWithholdingTable) or not _table_is_checked(table):
        raise StateWithholdingError("A sourced state withholding table, built with "
                                    "StateWithholdingTable.from_mapping, is required.")
    if not isinstance(certificate, StateCertificate):
        raise StateWithholdingError("The employee's state withholding certificate is required.")
    if type(pay_date) is not date:
        raise StateWithholdingError("Pay date is required.")
    if certificate.jurisdiction != table.jurisdiction:
        raise StateWithholdingError("The certificate and the table are for different states.")
    if not table.effective_from <= pay_date <= table.effective_to:
        raise StateWithholdingError(
            f"The {table.jurisdiction} table does not cover wages paid on {pay_date.isoformat()}.")
    if not isinstance(pay_frequency, str) or pay_frequency not in table.pay_frequencies:
        raise StateWithholdingError(
            f"The {table.jurisdiction} table does not cover {pay_frequency!r} pay.")
    if not isinstance(certificate.filing_status, str) or certificate.filing_status not in table.brackets:
        raise StateWithholdingError(
            f"The {table.jurisdiction} table has no filing status {certificate.filing_status!r}.")
    allowances = certificate.allowances
    if isinstance(allowances, bool) or not isinstance(allowances, int) or not 0 <= allowances <= 99:
        raise StateWithholdingError("Allowances must be a whole number from 0 to 99.")
    if not isinstance(certificate.exempt, bool):
        raise StateWithholdingError("Exempt must be true or false.")
    wages = _decimal(taxable_wages, "State taxable wages")
    extra = _decimal(certificate.extra_withholding, "Extra withholding")
    if wages.quantize(_CENT) != wages or extra.quantize(_CENT) != extra:
        raise StateWithholdingError("Wages and extra withholding must be whole cents.")
    if certificate.exempt:
        if extra:
            raise StateWithholdingError("An exempt certificate cannot also ask for extra withholding.")
        return MappingProxyType({"withholding": "0.00", "source_id": table.source_id,
                                 "annual_taxable": "0.00", "exempt": True})
    periods = _PERIODS[pay_frequency]
    annual = wages * periods
    adjusted = max(annual - table.standard_deduction[certificate.filing_status]
                   - table.allowance_deduction * allowances, Decimal("0"))
    annual_tax = max(_tax(table.brackets[certificate.filing_status], adjusted)
                     - table.allowance_credit * allowances, Decimal("0"))
    per_period = (annual_tax / periods).quantize(_CENT, rounding=ROUND_HALF_UP)
    withholding = min(per_period + extra, wages)
    return MappingProxyType({"withholding": f"{withholding:.2f}",
                             "source_id": table.source_id,
                             "annual_taxable": f"{adjusted.quantize(_CENT, rounding=ROUND_HALF_UP):.2f}",
                             "exempt": False})
