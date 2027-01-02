"""Mississippi quarterly wage report as the MDES ICESA upload file (UIWAGE.TXT).

Layout: Mississippi Department of Employment Security, "Wage Reporting Requirements on Magnetic Media", ICESA format,
revised 02/2012, Appendix A (the S record), read 2027-01-02: 275 characters per record, CR LF after each, upper case,
money as cents with no decimal point, right-justified and zero-filled, FIPS state code 28, taxing entity "UTAX",
reporting period MMYYYY for the quarter's last month. Aera does not keep weeks or hours worked, so those stay blank;
tips, SDI, dates first employed and of separation are left empty or zero where Aera has nothing. Aera only writes the
file; MDES checks it when it is uploaded with the UI-2.
"""
from decimal import Decimal

from aera import state_returns
from aera.payroll_v1 import workers_on_12th

RECORD = 275
_QUARTER_END = {1: "03", 2: "06", 3: "09", 4: "12"}


class MsWagesError(ValueError):
    pass


def _text(value, length):
    return str(value or "").upper()[:length].ljust(length)


def _money(value, length, what):
    value = Decimal(value)
    if value < 0:
        raise MsWagesError(f"{what} cannot be negative in the Mississippi file.")
    cents = str(int((value * 100).to_integral_value()))
    if len(cents) > length:
        raise MsWagesError(f"{what} is too large for the Mississippi file.")
    return cents.rjust(length, "0")


def _digits(value, what, length):
    text = "".join(c for c in str(value or "") if c.isdigit())
    if len(text) != length:
        raise MsWagesError(f"Add {what} ({length} digits) under Details before making the Mississippi upload file.")
    return text


def _name(value, what):
    text = " ".join(str(value or "").replace(",", " ").split()).upper()
    if not text:
        raise MsWagesError(f"Add {what} under Details before making the Mississippi upload file.")
    return text


def wage_file(runs, quarter, employer, employees, year=2026, training_rate_percent="0"):
    """Bytes of UIWAGE.TXT: one S record per employee paid Mississippi wages in the quarter."""
    result = state_returns.build_return(runs, "MS", year, quarter, "0", training_rate_percent)
    account = _digits(employer.get("state_id", ""), "the Mississippi employer account number (state ID)", 10)
    period = _QUARTER_END[quarter] + str(year)
    mine = [r for run in runs if run.status == "approved" and run.pay_date.year == year
            and (run.pay_date.month - 1) // 3 + 1 == quarter for r in run.results if r.state == "MS"]
    months = [(quarter - 1) * 3 + 1 + n for n in range(3)]
    known = bool(result.workers_on_12th)
    lines = []
    for row in result.employees:
        person = employees.get(row.employee_id, {})
        ssn = _digits(person.get("ssn", ""), f"{row.name}'s Social Security number", 9)
        own = [r for r in mine if r.employee_id == row.employee_id]
        state_wages = sum((r.state_wages for r in own), Decimal("0"))
        withheld = sum((r.state_income_tax for r in own), Decimal("0"))
        tips = sum((r.tips or Decimal("0") for r in own), Decimal("0"))
        flags = "".join(str(min(1, workers_on_12th(own, year, m))) for m in months) if known else "   "
        record = "".join((
            "S", ssn, _text(_name(person.get("last"), f"{row.name}'s last name"), 20),
            _text(_name(person.get("first"), f"{row.name}'s first name"), 12), _text(person.get("middle", "")[:1], 1),
            "28", " " * 4,
            _money(row.wages, 14, f"{row.name}'s gross wages"), _money(row.wages, 14, f"{row.name}'s UI wages"),
            _money(row.excess_wages, 14, f"{row.name}'s excess wages"),
            _money(row.taxable_wages, 14, f"{row.name}'s taxable wages"),
            "0" * 15, _money(tips, 9, f"{row.name}'s tips"), " " * 2, " " * 3, " " * 8, "UTAX",
            _text(account, 15), " " * 15,
            _money(state_wages, 14, f"{row.name}'s state taxable wages"),
            _money(withheld, 14, f"{row.name}'s Mississippi tax withheld"),
            " " * 2, " ", " ", " ", "1" if str(person.get("officer", "")).lower() in ("1", "yes", "true") else "0",
            " ", flags, period, " " * 6, " " * 6, " " * 43))
        if len(record) != RECORD:
            raise AssertionError(f"record is {len(record)} characters, not {RECORD}")
        lines.append(record)
    if not lines:
        raise MsWagesError("No Mississippi wages were paid in this quarter; there is nothing to upload.")
    return ("\r\n".join(lines) + "\r\n").encode("ascii", errors="replace")
