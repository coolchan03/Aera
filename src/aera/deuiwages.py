"""Delaware unemployment (UC-8A) quarterly wage report as the Division of Unemployment Insurance upload file.

Layout: Delaware Department of Labor, Division of Unemployment Insurance, "Magnetic Reporting Requirements" (read
2027-01-02 at laborfiles.delaware.gov/main/dui/forms/): 275 characters per record, one E (employer) record then one S
(employee) record per worker, delivered as a .txt file. E: MMYY of the quarter's last month, FEIN, 6-digit state
account number, employer name, blocking factor 25. S: SSN, first and middle initials, last name (24), state code 10,
MMYY, wages (9 digits), weeks worked in the quarter. The layout refers to SSA Pub. 42-007 TIB(4) for general rules,
so wages are written as dollars and cents with no decimal point, right-justified and zero-filled, and each record
ends with CR LF. The layout gives no line endings or money format of its own, so check the first upload with the
Division. Wages are the pay runs' unemployment wages, as on the UC-8A. Weeks worked come from each employee's saved
details (the same "weeks worked" used for the paid leave file); Aera only writes the file.
"""
from decimal import Decimal

from aera import state_returns

RECORD = 275
_QUARTER_END = {1: "03", 2: "06", 3: "09", 4: "12"}


class DeUiWagesError(ValueError):
    pass


def _text(value, length):
    return " ".join(str(value or "").replace(",", " ").split()).upper()[:length].ljust(length)


def _digits(value, what, length):
    text = "".join(c for c in str(value or "") if c.isdigit())
    if len(text) != length:
        raise DeUiWagesError(f"Add {what} ({length} digits) under Details before making the Delaware file.")
    return text


def _cents(value, what):
    value = Decimal(value)
    if value < 0:
        raise DeUiWagesError(f"{what} cannot be negative in the Delaware file.")
    text = str(int((value * 100).to_integral_value()))
    if len(text) > 9:
        raise DeUiWagesError(f"{what} is too large for the 9-digit wage field in the Delaware file.")
    return text.rjust(9, "0")


def wage_file(runs, quarter, employer, employees, year=2026):
    """Bytes of the .txt file. employer and employees are the saved tax details (Tax forms, Details)."""
    result = state_returns.build_return(runs, "DE", year, quarter, "0")
    if not result.employees:
        raise DeUiWagesError("No approved Delaware unemployment wages in that quarter.")
    period = _QUARTER_END[quarter] + f"{year % 100:02d}"
    fein = _digits(employer.get("ein", ""), "the employer's federal EIN", 9)
    account = _digits(employer.get("de_ui_account", "") or employer.get("state_id", ""),
                      "the Delaware unemployment account number", 6)
    name = _text(employer.get("name", ""), 50)
    if not name.strip():
        raise DeUiWagesError("Add the employer's name under Details before making the Delaware file.")
    lines = ["".join(("E", period, fein, "  ", account, " ", name, " " * 87, "25")).ljust(RECORD)]
    for row in result.employees:
        person = employees.get(row.employee_id, {})
        ssn = _digits(person.get("ssn", ""), f"{row.name}'s Social Security number", 9)
        first, last = _text(person.get("first", ""), 1), _text(person.get("last", ""), 24)
        if not first.strip() or not last.strip():
            raise DeUiWagesError(f"Add {row.name}'s first and last name under Details before making the Delaware file.")
        weeks = str(person.get("de_weeks", "")).strip()
        if not weeks.isdigit() or int(weeks) > 14:
            raise DeUiWagesError(f"Add {row.name}'s weeks worked in the quarter (0 to 14) under Details before "
                                 "making the Delaware file.")
        record = "".join(("S", ssn, first, _text(person.get("middle", ""), 1), " ", last, " " * 86, "10", "  ",
                          period, _cents(row.wages, f"{row.name}'s wages"), " " * 9, weeks.rjust(2, "0")))
        lines.append(record.ljust(RECORD))
    for line in lines:
        if len(line) != RECORD:
            raise DeUiWagesError("Internal error: a Delaware record is not 275 characters.")
    return "".join(line + "\r\n" for line in lines).encode("ascii", "replace")
