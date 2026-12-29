"""Texas quarterly wage report as the TxUS employer CSV upload file.

Layout: section 8.b of the Texas Workforce Commission's TxUS Wage Report Specifications (revised 12/15/2026).
Records 0 (submitter), 1 (employer totals), 2 (one per employee) and 3 (final). Money is written without a decimal
point. Optional fields Aera does not keep (job title, occupation code, dates worked, hours, pay rate) are left
blank. Aera only writes the file; upload it in TxUS, which checks it."""
import csv
import io
from datetime import date

from aera import state_returns
from aera.payroll_v1 import workers_on_12th

_QUARTER_END = {1: "03", 2: "06", 3: "09", 4: "12"}


class TxusError(ValueError):
    pass


def _cents(value):
    return str(int(value * 100))


def _digits(value, what, length=None):
    text = "".join(c for c in str(value) if c.isdigit())
    if not text or (length and len(text) != length):
        raise TxusError(f"Add {what} under Details before making the Texas upload file.")
    return text


def wage_file(runs, quarter, employer, employees, year=2026):
    """CSV bytes. employer and employees are the saved tax details (Tax forms, Details)."""
    result = state_returns.build_return(runs, "TX", year, quarter, "0")
    for key, what in (("name", "the employer's name"), ("contact", "a contact name"), ("email", "a contact email")):
        if not str(employer.get(key, "")).strip():
            raise TxusError(f"Add {what} under Details before making the Texas upload file.")
    ein, account = _digits(employer.get("ein", ""), "the EIN", 9), _digits(employer.get("state_id", ""),
                                                                          "the Texas account number (state ID)")
    period = _QUARTER_END[quarter] + str(year)
    mine = [r for run in runs if run.status == "approved" and run.pay_date.year == year
            for r in run.results if r.state == "TX"]
    months = [(quarter - 1) * 3 + 1 + n for n in range(3)]
    known = bool(result.workers_on_12th)
    rows = [["0", ein, employer["name"], employer.get("address", ""), employer.get("city", ""), "",
             "".join(c for c in employer.get("zip", "") if c.isdigit())[:5], "", employer["contact"],
             _digits(employer.get("phone", ""), "a contact phone number"), "", employer["email"]],
            ["1", account, period, _cents(result.total_wages), _cents(result.total_taxable_wages),
             _cents(result.total_excess_wages), *([str(n) for n in result.workers_on_12th] if known else ["", "", ""]),
             "1" if result.employees else "0"]]
    for row in result.employees:
        person = employees.get(row.employee_id, {})
        ssn = _digits(person.get("ssn", ""), f"{row.name}'s Social Security number", 9)
        if not person.get("first", "").strip() or not person.get("last", "").strip():
            raise TxusError(f"Add {row.name}'s first and last name under Details before making the Texas upload file.")
        flags = ["", "", ""]
        if known:
            own = [r for r in mine if r.employee_id == row.employee_id]
            flags = [str(workers_on_12th(own, year, month)) for month in months]
        rows.append(["2", account, period, ssn, person["first"].strip(), "", person["last"].strip(),
                     _cents(row.wages), "", "", *flags, "0"] + [""] * 11)
    rows.append(["3", str(len(result.employees)), _cents(result.total_wages)])
    out = io.StringIO()
    csv.writer(out, lineterminator="\r\n").writerows(rows)
    return out.getvalue().encode("utf-8")
