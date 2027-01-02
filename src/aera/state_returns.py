"""Quarterly unemployment return worksheets for Texas, Mississippi and Delaware, built from approved pay runs.

These are worksheets, not e-file formats and not official forms. They show only items verified from the
sources below on 2026-12-25. The employer contribution rate is supplied by the user; nothing here guesses
an employer's assigned rate, a training rate, or a late-filing penalty. Only approved pay runs are used.

Texas (TWC):
- TWC Form C-3 (Employer's Quarterly Report): Item 4 tax rate, Item 7 quarterly report period,
  Item 13 total wages paid, Item 14 taxable wages paid, Item 15 tax due (Item 14 x Item 4).
  TWC's computation worksheet names Items 4, 7, 14 and 15; TWC's Form C-83 instructions name Lines 13 and
  14 of Form C-3. TWC's 2026 tax-rate page gives the $9,000 taxable wage base. TWC's due-date page gives
  the last day of the month after each quarter (next business day for a weekend or legal holiday).
- TWC requires electronic filing (Rules 815.107 and 815.109); paper C-3/C-4 forms only with a hardship
  waiver. Aera does not produce the TWC upload file formats.

Mississippi (MDES):
- MDES Form UI-2 (Employer's Quarterly Contribution Report), Items 5-10: total gross wages, non-taxable
  wages, taxable wages (Item 5 minus Item 6), UI contributions (Item 7 x UI contribution rate), training
  contributions (Item 7 x training rate), and total contributions (Items 8 + 9). Form UI-3 (Employer's
  Quarterly Wage Report) Items 1-3: employee SSN, employee name, total gross wages paid.
- MDES's downloadable-forms page lists "UI-2/3 R and Instructions" for periods beginning 2011. On
  2026-12-25 MDES returned a service notice instead of the PDF (its online services were offline after a
  cyberattack), so items 5-10 were confirmed from MDES-hosted UI-2/3 instruction text indexed from the
  earlier MDES PDF, and the $14,000 wage base and due dates from the MDES FAQ and due-date pages. Check
  the current MDES form before filing. Aera does not store employee SSNs; the UI-3 worksheet leaves that
  column blank.
- MDES due dates: last day of the month after the quarter, next business day if it falls on a weekend.
  Legal holidays are not checked here.

Delaware (Division of Unemployment Insurance):
- Form UC-8 lines 2-10, with the UC-8A wage detail. Line numbers, the April 30 / July 31 / October 31 /
  January 31 deadlines and the $14,500 base were taken from the implementation manual in docs/reference, which
  cites the 2026 form; the form was not re-read here. Line 1 (workers on the 12th of each month) is not worked
  out: pay runs do not record service periods. Credits, interest and penalty are entered by the user.

Wages are the pay runs' state-unemployment wages (gross less pre-tax cafeteria and HSA amounts, with the
same rules aera.payroll_v1 uses for SUTA). The taxable wage base is applied per employee for the calendar
year using approved earlier quarters in the same state. The return's UI contribution is compared with
the SUTA accrued in the approved pay runs; a difference or a pay run without a SUTA rate is reported, never
hidden.

The DOL report in aera.state_unemployment is effective July 2026. Its bases agree with the 2026 TWC rate
table ($9,000) and the MDES FAQ ($14,000) checked 2026-12-25, so all four 2026 quarters use those bases.
For 2027 the bases are the ones set by law in aera.state_unemployment.BASES_2027 (TX $9,000, MS $14,000, DE $16,500,
read 2027-01-01). The line layout is the 2026 one: no 2027 revision of these forms had been found on that date, so a
2027 worksheet says to check the current form.
"""
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from io import BytesIO
from xml.sax.saxutils import escape

from aera import state_unemployment, payroll_v1

RETRIEVED = "2026-12-25"
SUPPORTED_YEARS = (state_unemployment.YEAR, 2027)
CENT = Decimal("0.01")
MAX_RATE = Decimal("20")
MONTHS = {1: "January-March", 2: "April-June", 3: "July-September", 4: "October-December"}

SOURCES = {
    "TX": (
        ("TWC, Tax Report & Payment Due Dates",
         "https://www.twc.texas.gov/programs/unemployment-tax/tax-report-payment-due-dates"),
        ("TWC, Reporting & Determining Taxable Wages",
         "https://www.twc.texas.gov/programs/unemployment-tax/reporting-determining-taxable-wages"),
        ("TWC UTS, Computation Worksheet for Unemployment Tax (Items 4, 7, 14, 15)",
         "https://apps.twc.texas.gov/UITAXSERV/completedWorksheetTaxInterestPenalty.do"),
        ("TWC, Form C-83 instructions (Form C-3 lines 13 and 14)",
         "https://www.twc.texas.gov/instructions-completing-wage-distribution-request-joint-application-partial-transfer-compensation-experience-form-c-83"),
        ("TWC, Unemployment Insurance Tax Rates (2026 taxable wage base)",
         "https://www.twc.texas.gov/programs/unemployment-tax/tax-rates"),
        ("TWC, Tax Forms & Instructions (electronic filing rule; Forms C-3 and C-4)",
         "https://www.twc.texas.gov/programs/unemployment-tax/forms"),
    ),
    "MS": (
        ("MDES, Quarterly Report and Tax Due Dates",
         "https://mdes.ms.gov/employers/unemployment-tax/reporting-and-filing/quarterly-report-and-tax-due-dates"),
        ("MDES, Employer FAQs (taxable wage base $14,000; Forms UI-2, UI-3 and UI-3B)",
         "https://mdes.ms.gov/employer-faqs"),
        ("MDES, Downloadable Forms (Form UI-2/3 R and Instructions)",
         "https://mdes.ms.gov/employers/unemployment-tax/reporting-and-filing/downloadable-forms"),
        ("MDES, Form UI-2/3 instructions item text (earlier MDES-hosted PDF; current PDF was offline on 2026-12-25)",
         "https://mdes.ms.gov/media/20439/Form_UI_2_3.pdf"),
        ("Mississippi Code 71-5-353 (Workforce Investment and Training contribution rate)",
         "https://law.justia.com/codes/mississippi/title-71/chapter-5/article-7/section-71-5-353"),
    ),
    "DE": (
        ("Delaware DOL, 2026 Forms UC-8 and UC-8A", "https://laborfiles.delaware.gov/main/dui/forms/2026_UC8_8A.pdf"),
        ("Delaware DOL, UI Employer Handbook (deadlines)",
         "https://laborfiles.delaware.gov/main/dui/handbook/UI%20Employer%20Handbook.pdf"),
        ("Delaware DOL, Employer Services (2026 rates and wage base)",
         "https://labor.delaware.gov/divisions/unemployment-insurance/employer-services/"),
    ),
}

_FORMS = {
    "TX": {
        "name": "Texas",
        "agency": "Texas Workforce Commission (TWC)",
        "form": "TWC Form C-3, Employer's Quarterly Report",
        "short": "TWC-C-3",
        "basis": "gross wages paid",
    },
    "MS": {
        "name": "Mississippi",
        "agency": "Mississippi Department of Employment Security (MDES)",
        "form": "MDES Form UI-2, Employer's Quarterly Contribution Report, and Form UI-3, "
                "Employer's Quarterly Wage Report",
        "short": "MDES-UI-2-UI-3",
        "basis": "gross wages paid",
    },
    "DE": {
        "name": "Delaware",
        "agency": "Delaware Division of Unemployment Insurance",
        "form": "Form UC-8, Quarterly Tax Report, and Form UC-8A, Quarterly Payroll Report",
        "short": "DE-UC-8",
        "basis": "gross wages paid",
    },
}
SUPPORTED_STATES = "Texas (TX), Mississippi (MS) or Delaware (DE)"
GENERIC_SOURCES = (("U.S. DOL, Significant Provisions of State UI Laws (wage bases and rate ranges)",
                    state_unemployment.SOURCE_URL),)


class StateReturnError(ValueError):
    pass


@dataclass(frozen=True)
class EmployeeReturn:
    employee_id: str
    name: str
    wages: Decimal
    prior_wages: Decimal
    taxable_wages: Decimal
    excess_wages: Decimal


@dataclass(frozen=True)
class ReturnResult:
    state: str
    state_name: str
    agency: str
    form: str
    form_short: str
    year: int
    quarter: int
    period_start: date
    period_end: date
    due_date: date
    wage_base: Decimal
    rate_percent: Decimal
    training_rate_percent: Decimal | None
    employees: tuple
    total_wages: Decimal
    total_excess_wages: Decimal
    total_taxable_wages: Decimal
    ui_contribution: Decimal
    training_contribution: Decimal | None
    total_due: Decimal
    payroll_suta: Decimal
    payroll_difference: Decimal
    unpriced_results: int
    reconciled: bool
    warnings: tuple
    sources: tuple
    payroll_training: Decimal = Decimal("0.00")
    workers_on_12th: tuple = ()  # per month of the quarter, only when every run paid in it records its pay period
    credit: Decimal = Decimal("0.00")  # Delaware UC-8 lines 6, 8 and 9
    interest: Decimal = Decimal("0.00")
    penalty: Decimal = Decimal("0.00")

    @property
    def period_label(self):
        return f"{self.year} Q{self.quarter}"


def _cents(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def money(value):
    return f"${value:,.2f}"


def signed_money(value):
    return f"-${abs(value):,.2f}" if value < 0 else f"${value:,.2f}"


def rate_text(rate):
    return f"{rate.quantize(CENT)}%"


def _rate(value, label, *, required=True):
    if value is None:
        if required:
            raise StateReturnError(f"Enter the {label}.")
        return None
    if isinstance(value, bool):
        raise StateReturnError(f"The {label} must be a number such as 2.70.")
    if isinstance(value, str):
        value = value.strip()
        if not value:
            if required:
                raise StateReturnError(f"Enter the {label}.")
            return None
    try:
        rate = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise StateReturnError(f"The {label} must be a number such as 2.70.") from None
    if not rate.is_finite():
        raise StateReturnError(f"The {label} must be a finite number.")
    if rate < 0:
        raise StateReturnError(f"The {label} cannot be negative.")
    if rate > MAX_RATE:
        raise StateReturnError(f"The {label} must be {MAX_RATE} percent or less.")
    return rate


def _amount(value, label):
    text = str(value if value is not None else "").strip() or "0"
    try:
        amount = Decimal(text)
    except InvalidOperation:
        raise StateReturnError(f"The {label} must be a dollar amount.") from None
    if not amount.is_finite() or amount < 0 or amount != amount.quantize(CENT):
        raise StateReturnError(f"The {label} must be zero or more, in dollars and cents.")
    return amount.quantize(CENT)


def _due_date(year, quarter):
    """Last day of the month after the quarter; a Saturday or Sunday moves to Monday.
    Agency holidays are not in the table and are not checked."""
    month = 3 * quarter + 1
    next_year = year
    if month == 13:
        month, next_year = 1, year + 1
    last = date(next_year, month, monthrange(next_year, month)[1])
    if last.weekday() == 5:
        return last + timedelta(days=2)
    if last.weekday() == 6:
        return last + timedelta(days=1)
    return last


def date_text(day):
    return f"{day.strftime('%B')} {day.day}, {day.year}"


def item7_code(year, quarter):
    """TWC Item 7 quarterly report period: quarter digit followed by the four-digit year (1st Quarter 2012 = 12012)."""
    return f"{quarter}{year:04d}"


def _period(year, quarter):
    start = date(year, 3 * (quarter - 1) + 1, 1)
    month = 3 * quarter
    end = date(year, month, monthrange(year, month)[1])
    return start, end


def _configuration(state):
    """Texas, Mississippi and Delaware follow their own forms' lines. Every other state in the Department of Labor
    table gets a plain quarterly worksheet (total, excess and taxable wages, contribution at the assigned rate) whose
    figures are copied onto that state's own return; its lines are not the state's item numbers."""
    if not isinstance(state, str):
        raise StateReturnError(f"Choose {SUPPORTED_STATES} or another state's two-letter code.")
    code = state.strip().upper()
    if code in _FORMS:
        return code, _FORMS[code]
    if code in state_unemployment.TABLE:
        return code, {"name": code, "agency": f"{code} state unemployment agency",
                      "form": "quarterly unemployment wage worksheet (copy the figures onto the state's own return)",
                      "short": f"{code}-UI", "basis": "gross wages paid", "generic": True}
    raise StateReturnError(f"No unemployment wage base is known for {code!r}.")


def build_return(runs, state, year, quarter, rate_percent, training_rate_percent=None, *, credit=None,
                 interest=None, penalty=None, zero_wages=False):
    """Build a TX, MS or DE unemployment return worksheet from pay runs. zero_wages confirms a report for a
    quarter with no covered wages. credit, interest and penalty are Delaware UC-8 lines 6, 8 and 9. Raises StateReturnError and builds nothing
    when the state, period, rate or approved pay-run data is missing or unsupported."""
    code, form = _configuration(state)
    if isinstance(year, bool) or not isinstance(year, int):
        raise StateReturnError("Tax year must be a whole number such as 2026.")
    if year not in SUPPORTED_YEARS:
        raise StateReturnError(f"Only {' and '.join(map(str, SUPPORTED_YEARS))} returns are supported. The state "
                               "wage bases are not confirmed for other years.")
    if isinstance(quarter, bool) or not isinstance(quarter, int) or not 1 <= quarter <= 4:
        raise StateReturnError("Quarter must be 1, 2, 3 or 4.")
    rate = _rate(rate_percent, "employer UI contribution rate")
    training = None
    if code == "MS":
        training = _rate(training_rate_percent, "Mississippi training contribution rate")
        if training is None:
            raise StateReturnError("Mississippi needs the training contribution rate. Enter 0 if no training "
                                   "contribution rate applies to this employer.")
    elif training_rate_percent is not None:
        raise StateReturnError(f"{form['name']} has one employer tax rate; do not give a training contribution rate "
                               f"for {form['name']}.")
    credit, interest, penalty = (_amount(v, label) for v, label in
                                 ((credit, "credit"), (interest, "interest"), (penalty, "penalty")))
    if code != "DE" and (credit or interest or penalty):
        raise StateReturnError("Credit, interest and penalty are entered for Delaware only.")

    start, end = _period(year, quarter)
    if year == 2027 and code not in state_unemployment.BASES_2027:
        raise StateReturnError(f"The {code} 2027 unemployment wage base is not confirmed in Aera yet, so no 2027 "
                               "worksheet is built.")
    base = state_unemployment.BASES_2027[code] if year == 2027 else state_unemployment.info(code)[0]
    current, names, seen, taxed, before_quarter = {}, {}, {}, {}, {}
    payroll_suta = payroll_training = Decimal("0.00")
    unpriced = 0
    selected = 0
    for run in sorted(runs or (), key=lambda r: (getattr(r, "pay_date", date.min), getattr(r, "run_id", ""))):
        if getattr(run, "status", "") != "approved":
            continue
        paid_on = getattr(run, "pay_date", None)
        if not isinstance(paid_on, date) or paid_on.year != year:
            continue
        for result in run.results:
            if result.state != code:
                continue
            # Runs saved before the unemployment wages were recorded fall back to the FICA wages.
            wages = Decimal(result.fica_wages if result.suta_wages is None else result.suta_wages)
            if wages < 0:
                raise StateReturnError(f"{result.employee_id}: negative unemployment wages in pay run {run.run_id}.")
            if paid_on > end:
                continue
            # The recorded prior wages carry an opening balance from before this company file.
            earlier = max(seen.get(result.employee_id, Decimal("0")), result.prior_suta or Decimal("0"))
            seen[result.employee_id] = earlier + wages
            if paid_on >= start:
                selected += 1
                taxable, _ = state_unemployment.contribution(code, wages, earlier, rate,
                                                             wage_base=base if result.suta_wage_base is None
                                                             else result.suta_wage_base)
                before_quarter.setdefault(result.employee_id, earlier)
                current[result.employee_id] = current.get(result.employee_id, Decimal("0")) + wages
                taxed[result.employee_id] = taxed.get(result.employee_id, Decimal("0")) + taxable
                names[result.employee_id] = result.name
                payroll_suta += Decimal(result.suta_employer)
                payroll_training += Decimal(result.training_employer)
                if not result.suta_figured:
                    unpriced += 1
    if not selected and not zero_wages:
        raise StateReturnError(f"No approved {form['name']} pay runs were paid in {MONTHS[quarter]} {year}. "
                               "Approve the pay runs first, or confirm a report with no covered wages; "
                               "nothing is built.")
    if selected and zero_wages:
        raise StateReturnError(f"Approved {form['name']} pay runs were paid in this quarter, so it is not a report "
                               "with no covered wages.")

    employees = tuple(
        EmployeeReturn(employee_id, names[employee_id], current[employee_id], before_quarter[employee_id],
                       taxed[employee_id], current[employee_id] - taxed[employee_id])
        for employee_id in sorted(current, key=lambda eid: (names.get(eid, "").lower(), eid)))
    total_wages = sum((e.wages for e in employees), Decimal("0"))
    total_taxable = sum((e.taxable_wages for e in employees), Decimal("0"))
    total_excess = sum((e.excess_wages for e in employees), Decimal("0"))
    if total_taxable + total_excess != total_wages:
        raise StateReturnError("Wage totals do not add up; nothing is built.")
    ui_contribution = _cents(total_taxable * rate / Decimal("100"))
    payroll_suta = _cents(payroll_suta)
    difference = ui_contribution - payroll_suta
    training_contribution = None
    if code == "MS":
        training_contribution = _cents(total_taxable * training / Decimal("100"))
        total_due = ui_contribution + training_contribution
    else:
        total_due = ui_contribution
    payroll_training = _cents(payroll_training)
    if code == "DE":
        if credit > ui_contribution:
            raise StateReturnError("The credit is larger than the tax due. Settle the unused credit with the agency.")
        total_due = ui_contribution - credit + interest + penalty
    reconciled = difference == 0 and unpriced == 0
    covered = [(r, run.pay_date) for run in runs or () if run.status == "approved" and run.pay_date.year == year
               for r in run.results if r.state == code]
    counts = ()
    if all(r.period for r, paid_on in covered if start <= paid_on <= end):
        counts = tuple(payroll_v1.workers_on_12th([r for r, _ in covered], year, start.month + n) for n in range(3))
    warnings = []
    if form.get("generic"):
        warnings.append(f"{code} has no form of its own in Aera. The figures use the state's wage base from the "
                        "Department of Labor table; the due date is the usual last day of the month after the quarter. "
                        "Check both, and any surcharges or extra lines, on the state's own return.")
    if year == 2027:
        warnings.append("The lines follow the 2026 form. Compare them with the agency's current 2027 form before filing.")
    excluded = sum(1 for run in runs if run.status == "approved" and run.pay_date.year == year
                   and (run.pay_date.month - 1) // 3 + 1 == quarter
                   for r in run.results if r.state == code and r.suta_status)
    if excluded:
        warnings.append(f"{excluded} result(s) are marked exempt or reimbursing for unemployment. Remove those "
                        "wages from this worksheet by hand before filing.")
    if rate == 0:
        warnings.append("The employer UI rate is 0.00%. Confirm that rate with the agency before filing.")
    if unpriced:
        warnings.append(f"{unpriced} approved pay-run result(s) in this quarter had no SUTA rate, so payroll "
                        "SUTA accrued is understated. Re-run or adjust those pay runs before reconciling.")
    if difference != 0:
        warnings.append(f"The return UI contribution ({money(ui_contribution)}) differs from payroll SUTA accrued "
                        f"({money(payroll_suta)}) by {signed_money(difference)}. Reconcile before filing.")
    if code == "MS" and training_contribution != payroll_training:
        warnings.append(f"The training contribution ({money(training_contribution)}) differs from the amount accrued "
                        f"in approved pay runs ({money(payroll_training)}). Enter the training rate on the pay runs "
                        "or post the difference before filing.")
    return ReturnResult(
        state=code, state_name=form["name"], agency=form["agency"], form=form["form"], form_short=form["short"],
        year=year, quarter=quarter, period_start=start, period_end=end, due_date=_due_date(year, quarter),
        wage_base=base, rate_percent=rate, training_rate_percent=training, employees=employees,
        total_wages=total_wages, total_excess_wages=total_excess, total_taxable_wages=total_taxable,
        ui_contribution=ui_contribution, training_contribution=training_contribution, total_due=total_due,
        payroll_suta=payroll_suta, payroll_difference=difference, unpriced_results=unpriced,
        reconciled=reconciled, warnings=tuple(warnings), sources=SOURCES.get(code, GENERIC_SOURCES), payroll_training=payroll_training,
        workers_on_12th=counts,
        credit=credit, interest=interest, penalty=penalty)


def worksheet_lines(result):
    """(label, value) rows for the worksheet preview, in official item order where the item is verified."""
    base = f"${result.wage_base:,.0f}"
    rows = [
        ("Agency and form", f"{result.agency} - {result.form}"),
        ("Return period", f"{result.period_label} ({MONTHS[result.quarter]} {result.year})"),
        ("Due date", f"{date_text(result.due_date)} (check agency holidays)"),
    ]
    if result.state == "TX":
        rows += [
            ("Item 4 - Tax rate (employer-supplied)", rate_text(result.rate_percent)),
            ("Item 7 - Quarterly report period", item7_code(result.year, result.quarter)),
            ("Item 13 - Total (gross) wages paid this quarter", money(result.total_wages)),
            (f"Wages over the {base} annual base (not taxable)", money(result.total_excess_wages)),
            ("Item 14 - Taxable wages paid this quarter", money(result.total_taxable_wages)),
            ("Item 15 - Tax due (Item 14 x Item 4)", money(result.ui_contribution)),
            ("Payroll SUTA accrued in approved pay runs", money(result.payroll_suta)),
            ("Difference (Item 15 minus payroll SUTA)", signed_money(result.payroll_difference)),
            ("Reconciled with payroll SUTA", "Yes" if result.reconciled else "No"),
        ]
    elif result.state == "DE":
        rows += [
            ("Line 1 - Workers on the 12th of each month",
             ", ".join(map(str, result.workers_on_12th)) if result.workers_on_12th
             else "Enter from payroll periods (not every pay run records one)"),
            ("Line 2 - Total covered wages (UC-8A)", money(result.total_wages)),
            (f"Line 3 - Wages over the {base} annual base", money(result.total_excess_wages)),
            ("Line 4 - Taxable wages (line 2 minus line 3)", money(result.total_taxable_wages)),
            ("Assigned rate (employer-supplied)", rate_text(result.rate_percent)),
            ("Line 5 - Tax (line 4 x rate)", money(result.ui_contribution)),
            ("Line 6 - Approved credit", money(result.credit)),
            ("Line 7 - Line 5 minus line 6", money(result.ui_contribution - result.credit)),
            ("Line 8 - Interest", money(result.interest)),
            ("Line 9 - Penalty", money(result.penalty)),
            ("Line 10 - Total due (lines 7 + 8 + 9)", money(result.total_due)),
            ("Payroll SUTA accrued in approved pay runs", money(result.payroll_suta)),
            ("Difference (line 5 minus payroll SUTA)", signed_money(result.payroll_difference)),
            ("Reconciled with payroll SUTA", "Yes" if result.reconciled else "No"),
        ]
    elif result.state != "MS":
        rows += [
            ("Total wages paid this quarter", money(result.total_wages)),
            (f"Wages over the {base} annual base (not taxable)", money(result.total_excess_wages)),
            ("Taxable wages paid this quarter", money(result.total_taxable_wages)),
            ("Assigned rate (employer-supplied)", rate_text(result.rate_percent)),
            ("Contribution (taxable wages x rate)", money(result.ui_contribution)),
            ("Workers on the 12th of each month",
             ", ".join(map(str, result.workers_on_12th)) if result.workers_on_12th
             else "Enter from payroll periods (not every pay run records one)"),
            ("Payroll SUTA accrued in approved pay runs", money(result.payroll_suta)),
            ("Difference (contribution minus payroll SUTA)", signed_money(result.payroll_difference)),
            ("Reconciled with payroll SUTA", "Yes" if result.reconciled else "No"),
        ]
    else:
        rows += [
            ("Item 5 - Total gross wages paid this quarter", money(result.total_wages)),
            (f"Item 6 - Non-taxable wages paid this quarter (over the {base} annual base)",
             money(result.total_excess_wages)),
            ("Item 7 - Taxable wages paid this quarter (Item 5 minus Item 6)", money(result.total_taxable_wages)),
            ("Employer UI contribution rate (employer-supplied)", rate_text(result.rate_percent)),
            ("Item 8 - UI contributions due (Item 7 x UI rate)", money(result.ui_contribution)),
            ("Training contribution rate (employer-supplied)", rate_text(result.training_rate_percent)),
            ("Item 9 - Training contributions due (Item 7 x training rate)",
             money(result.training_contribution)),
            ("Item 10 - Total contributions due (Items 8 plus 9)", money(result.total_due)),
            ("Payroll SUTA accrued in approved pay runs", money(result.payroll_suta)),
            ("Training contributions accrued in approved pay runs", money(result.payroll_training)),
            ("Difference (Item 8 minus payroll SUTA)", signed_money(result.payroll_difference)),
            ("Reconciled with payroll UI contributions", "Yes" if result.reconciled else "No"),
        ]
    for warning in result.warnings:
        rows.append(("Check before filing", warning))
    return tuple(rows)


def employee_headers(result):
    base = f"${result.wage_base:,.0f}"
    return ("Employee ID", "Employee name", "UI wages this quarter", "Wages in earlier quarters",
            f"Taxable wages (up to {base})", "Wages over the base")


def employee_row(employee):
    return (employee.employee_id, employee.name, f"{employee.wages:,.2f}", f"{employee.prior_wages:,.2f}",
            f"{employee.taxable_wages:,.2f}", f"{employee.excess_wages:,.2f}")


def pdf_bytes(result, company_name=""):
    """A printable worksheet PDF. Not an official agency form and not an e-file format."""
    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import letter
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.lib.units import inch
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    except ImportError as error:
        raise StateReturnError("PDF output needs the reportlab package.") from error
    styles = getSampleStyleSheet()
    title = f"{result.agency}: {result.form}"
    story = [
        Paragraph(escape(title), styles["Title"]),
        Paragraph("WORKSHEET - NOT AN OFFICIAL FORM OR E-FILE. Check every figure with the agency before filing.",
                  styles["Heading3"]),
        Spacer(1, 8),
    ]
    if company_name:
        story.append(Paragraph("Employer: " + escape(str(company_name)), styles["Normal"]))
    story += [
        Paragraph("Employer account number: ____________________ (enter from the agency notice; not stored in Aera)",
                  styles["Normal"]),
        Paragraph(f"Return period: {result.period_label} ({MONTHS[result.quarter]} {result.year}). "
                  f"Due date: {date_text(result.due_date)} (weekends moved to Monday; check agency holidays).",
                  styles["Normal"]),
        Spacer(1, 8),
    ]
    summary = [[Paragraph(escape(label), styles["Normal"]), escape(value)] for label, value in worksheet_lines(result)]
    table = Table(summary, colWidths=[3.7 * inch, 3.0 * inch], hAlign="LEFT")
    table.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("BACKGROUND", (0, 0), (0, -1), colors.whitesmoke),
        ("ALIGN", (1, 0), (1, -1), "RIGHT"),
        ("FONTSIZE", (0, 0), (-1, -1), 8.5),
    ]))
    story += [table, Spacer(1, 10)]
    detail_title = {"TX": "Form C-4 wages list", "MS": "Form UI-3 wage report", "DE": "Form UC-8A"}.get(result.state, "Wages by employee")
    story.append(Paragraph(f"Employee detail ({detail_title})", styles["Heading3"]))
    rows = [list(employee_headers(result))] + [list(employee_row(e)) for e in result.employees]
    rows += [["", "Total", f"{result.total_wages:,.2f}", "", f"{result.total_taxable_wages:,.2f}",
              f"{result.total_excess_wages:,.2f}"]]
    detail = Table(rows, repeatRows=1, hAlign="LEFT")
    detail.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
        ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
        ("ALIGN", (2, 1), (-1, -1), "RIGHT"),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
    ]))
    story += [detail, Spacer(1, 10)]
    notes = [
        "Employee Social Security numbers are not stored in Aera. Enter them in the agency's filing system.",
        "Wages come from approved pay runs only. The taxable wage base is applied per employee for the calendar "
        "year using approved earlier quarters in the same state.",
        "The employer contribution rate is supplied by the user. The agency's assigned rate, late-filing interest "
        "or penalties, and any agency holiday adjustment are not guessed here.",
        "This worksheet is not an e-file format. Check the agency's current form, filing channel and "
        "instructions before filing.",
    ]
    for note in notes:
        story.append(Paragraph(escape(note), styles["Normal"]))
    story.append(Spacer(1, 8))
    story.append(Paragraph(f"Sources checked {RETRIEVED}:", styles["Heading4"]))
    for label, url in result.sources:
        story.append(Paragraph(escape(f"{label}: {url}"), styles["Normal"]))
    buffer = BytesIO()
    document = SimpleDocTemplate(buffer, pagesize=letter, leftMargin=0.6 * inch, rightMargin=0.6 * inch,
                                 topMargin=0.6 * inch, bottomMargin=0.6 * inch,
                                 title=f"{result.form_short} {result.period_label} worksheet")
    document.build(story)
    return buffer.getvalue()
