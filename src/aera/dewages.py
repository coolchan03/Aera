"""Delaware Paid Leave quarterly wage report as the LaborFirst CSV upload file.

Layout: Delaware Department of Labor, "Quarterly Report File Specifications" version 4.2.1 (1/23/2026) and its
Hours_and_Wage_Header_Template.csv. This is the Paid Leave report, not the unemployment UC-8 return. Aera does not
keep hours or weeks worked by quarter, so they come from each employee's saved details. Aera only writes the file;
LaborFirst checks it."""
import csv
import io
from decimal import Decimal

HEADER = ("Total Record Count", "Preparer Legal Name", "Preparer FEIN", "Employer Account Number", "Year", "Quarter",
          "Social Security Number", "First Name", "Middle Initial", "Last Name", "Employer Contribution %",
          "FICA Wages", "Combined Out of State Wages", "Total Hours", "Weeks Worked", "Adjustment Code")


class DeWagesError(ValueError):
    pass


def _whole(value, what, highest):
    text = str(value).strip()
    if not text.isdigit() or int(text) > highest:
        raise DeWagesError(f"Add {what} (0 to {highest}) under Details before making the Delaware file.")
    return str(int(text))


def _plain(value):
    """The layout does not allow commas in text fields."""
    return " ".join(str(value).replace(",", " ").split())


def wage_file(runs, quarter, employer, employees, year=2026):
    """CSV bytes. employer and employees are the saved tax details (Tax forms, Details)."""
    account = "".join(c for c in str(employer.get("state_id", "")) if c.isdigit())
    if len(account) not in (7, 8):
        raise DeWagesError("Add the 7 or 8 digit LaborFirst account number as the state ID under Details.")
    mine, elsewhere = {}, {}
    for run in runs:
        day = run.pay_date
        if run.status != "approved" or day.year != year or (day.month - 1) // 3 + 1 != quarter:
            continue
        for r in run.results:
            if r.state == "DE":
                mine.setdefault(r.employee_id, []).append(r)
            else:
                elsewhere[r.employee_id] = elsewhere.get(r.employee_id, Decimal("0")) + r.fica_wages
    if not mine:
        raise DeWagesError("No approved Delaware wages in that quarter.")
    rows = []
    for key, results in sorted(mine.items()):
        person, name = employees.get(key, {}), results[-1].employee_name
        ssn = "".join(c for c in str(person.get("ssn", "")) if c.isdigit())
        if len(ssn) != 9:
            raise DeWagesError(f"Add {name}'s Social Security number under Details before making the Delaware file.")
        first, last = _plain(person.get("first", "")), _plain(person.get("last", ""))
        if not first or not last:
            raise DeWagesError(f"Add {name}'s first and last name under Details before making the Delaware file.")
        worker = company = Decimal("0")
        for r in results:
            for code, ee, er in r.programs:
                if code == "DE-PL":
                    if er is None:
                        raise DeWagesError("The employer share of Delaware paid leave was not worked out on a pay "
                                           "run (no headcount), so the contribution percentage is unknown.")
                    worker, company = worker + ee, company + er
        if not worker + company:
            raise DeWagesError(f"{name} has no Delaware paid leave contribution on the quarter's pay runs.")
        rows.append([account, str(year), str(quarter), ssn, first, _plain(person.get("middle", ""))[:1], last,
                     str(int((company * 100 / (worker + company)).to_integral_value())),
                     f"{sum(r.fica_wages for r in results):.2f}", f"{elsewhere.get(key, Decimal('0')):.2f}",
                     _whole(person.get("de_hours", ""), f"{name}'s hours worked in the quarter", 2200),
                     _whole(person.get("de_weeks", ""), f"{name}'s weeks worked in the quarter", 14), ""])
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(HEADER)
    writer.writerows([str(len(rows)), "", "", *row] for row in rows)
    return out.getvalue().encode("utf-8")
