"""v1 payroll slice: gross and net per employee, federal taxes per run, approval and a journal
that is validated and posted through payroll_posting.py; a run stays "pending native" until a native post succeeds.

Federal income tax follows Pub 15-T 2026 Worksheet 1A (read in full). Standard withholding and
the Social Security wage base come from tax_rules.py. Pre-tax deductions reduce both the income
tax wages and the FICA wages (a Section 125-type treatment, stated as an assumption). A state
with an income tax refuses the run; a no-income-tax state needs a confirmed primary source.
"""
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from aera.payroll import PayrollError, payroll_cost_view
from aera.payroll_roles import PAYROLL_ROLES
from aera.payroll_flow import FlowJournal
from aera.payroll_records import validate_payroll_journal
from aera.state_payroll_taxes import (EMPLOYER_SIZES, StatePayrollError, leave_taxes,
                                     reference, suta_tax)
from aera.state_withholding import SUPPORTED_STATES, StateWithholdingError, withholding
from aera.tax_rules import (STANDARD_WITHHOLDING_2026, annual_percentage_tax, get_year,
                            no_wage_tax_confirmations)

CENT = Decimal("0.01")
# v1 scope list of no-wage-income-tax states. Only states in tax_rules.NO_WAGE_TAX_CONFIRMED_SOURCES
# are confirmed from a primary source; the rest refuse the run.
NO_WAGE_INCOME_TAX_STATES = ("AK", "FL", "NV", "NH", "SD", "TN", "TX", "WA", "WY")
FILING_STATUSES = ("single", "married", "head_of_household")  # married means Married Filing Jointly
JOURNAL_KEYS = ("wages", "employer_tax", "withholding", "fica", "futa", "deductions", "net_pay")


class PayrollV1Error(ValueError):
    pass


def _q(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class W4Inputs:
    step2_box: bool
    step3: Decimal
    step4a: Decimal
    step4b: Decimal
    step4c: Decimal


@dataclass(frozen=True)
class EmployeeInput:
    employee_id: str
    name: str
    state: str
    filing_status: str
    pay_periods: int
    regular_hours: object
    overtime_hours: Decimal
    hourly_rate: object
    salary: object
    overtime_threshold: Decimal
    overtime_multiplier: Decimal
    w4: object
    pretax: tuple = ()
    posttax: tuple = ()
    prior_ss: Decimal = Decimal("0")
    prior_medicare: Decimal = Decimal("0")
    prior_futa: Decimal = Decimal("0")
    state_allowances: int = 0  # state withholding certificate allowances (IL line 1, NC)
    state_line2_allowances: int = 0  # Illinois Form IL-W-4 line 2 only
    # State payroll cost inputs are opt-in so older pay runs keep their exact results. Any
    # non-default value below (or include_state_costs=True) turns on SUTA and leave costs.
    include_state_costs: bool = False
    suta_rate: object = None  # typed employer SUTA percent; None uses the sourced 2026 new-employer rate
    suta_construction: bool = False
    employer_size: str = "standard"  # standard, small or exempt for leave programs
    prior_state_wages: object = Decimal("0")  # year-to-date state wages before this period
    prior_leave_employee: object = None  # YTD employee leave amount, or a map keyed by program name


@dataclass(frozen=True)
class StateRules:
    """confirmed maps a no-income-tax state code to (primary source URL, read date).
    Defaults to the sourced table in tax_rules; a state missing from it refuses the run."""
    confirmed: dict = field(default_factory=no_wage_tax_confirmations)

    def unconfirmed_states(self):
        return tuple(s for s in NO_WAGE_INCOME_TAX_STATES if s not in self.confirmed)


@dataclass(frozen=True)
class EmployeeResult:
    employee_id: str
    name: str
    state: str
    gross: Decimal
    pretax: Decimal
    posttax: Decimal
    fica_wages: Decimal
    income_tax: Decimal
    state_income_tax: Decimal
    ss_employee: Decimal
    medicare_employee: Decimal
    additional_medicare: Decimal
    ss_employer: Decimal
    medicare_employer: Decimal
    futa_employer: Decimal
    net_pay: Decimal
    suta_employer: Decimal = Decimal("0.00")
    leave_employee: Decimal = Decimal("0.00")
    leave_employer: Decimal = Decimal("0.00")


def _gross(e):
    if e.salary is not None:
        return _q(Decimal(e.salary))
    if e.hourly_rate is None or e.regular_hours is None:
        raise PayrollV1Error("hourly employees need hours and a rate; salaried employees need a salary")
    rate = Decimal(e.hourly_rate)
    regular = min(Decimal(e.regular_hours), e.overtime_threshold)
    overtime = max(Decimal(e.regular_hours) - e.overtime_threshold, Decimal("0")) + Decimal(e.overtime_hours)
    return _q(regular * rate + overtime * rate * e.overtime_multiplier)


def _income_tax(e, fica_wages, year):
    if e.w4 is None:
        raise PayrollV1Error(f"{e.employee_id}: Form W-4 Step 2-4 inputs are required before income tax can be figured")
    if e.filing_status not in FILING_STATUSES:
        raise PayrollV1Error(f"{e.employee_id}: filing status {e.filing_status!r} is not supported in v1")
    get_year(year)
    standard = Decimal("0") if e.w4.step2_box else STANDARD_WITHHOLDING_2026[e.filing_status]
    periods = Decimal(e.pay_periods)
    annual = fica_wages * periods
    adjusted = max(Decimal("0"), annual + e.w4.step4a - (e.w4.step4b + standard))
    schedule = "checkbox" if e.w4.step2_box else "standard"
    tentative_per_period = annual_percentage_tax(adjusted, e.filing_status, schedule) / periods
    credit = e.w4.step3 / periods
    per_period = max(Decimal("0"), tentative_per_period - credit)
    return _q(per_period + e.w4.step4c)


def _state_tax(e, rules, wages, year):
    if e.state in NO_WAGE_INCOME_TAX_STATES:
        if e.state not in rules.confirmed:
            raise PayrollV1Error(f"{e.employee_id}: {e.state} has no wage income tax, but its primary source is not "
                                 "confirmed by a full read; run blocked, value not assumed to be zero")
        return Decimal("0.00")
    if e.state in SUPPORTED_STATES:
        try:
            return withholding(e.state, wages, e.pay_periods, e.filing_status, e.state_allowances,
                               e.state_line2_allowances, year)
        except StateWithholdingError as error:
            raise PayrollV1Error(f"{e.employee_id}: {error}") from None
    raise PayrollV1Error(f"{e.employee_id}: state income tax withholding for {e.state} is not in v1; "
                         f"sourced 2026 states are {', '.join(SUPPORTED_STATES)}; run refused")


def _state_costs_enabled(e):
    if e.include_state_costs:
        return True
    if e.suta_rate is not None or e.suta_construction or e.employer_size != "standard":
        return True
    if e.prior_leave_employee not in (None, {}, Decimal("0"), 0, "0", "0.00"):
        return True
    try:
        return Decimal(str(e.prior_state_wages)) != 0
    except (InvalidOperation, ValueError, TypeError):
        return True


def _state_amount(value, label):
    if isinstance(value, bool) or value is None:
        raise PayrollV1Error(f"{label} must be zero or greater")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, AttributeError):
        raise PayrollV1Error(f"{label} must be zero or greater") from None
    if not number.is_finite() or number < 0:
        raise PayrollV1Error(f"{label} must be zero or greater")
    return number


def _prior_leave_map(value, programs, employee_id):
    if value is None:
        return {}
    names = {program["name"] for program in programs}
    if isinstance(value, dict):
        unknown = sorted(set(value) - names)
        if unknown:
            raise PayrollV1Error(f"{employee_id}: prior_leave_employee has unknown program(s): {', '.join(unknown)}")
        clean = {}
        for name, amount in value.items():
            number = _state_amount(amount, f"{employee_id}: prior_leave_employee {name}")
            if number:
                clean[name] = number
        return clean
    number = _state_amount(value, f"{employee_id}: prior_leave_employee")
    if not number:
        return {}
    if len(programs) != 1:
        raise PayrollV1Error(f"{employee_id}: use a mapping by program name for prior_leave_employee "
                             f"because this state has {len(programs)} leave programs")
    return {programs[0]["name"]: number}


def state_cost_amounts(e, gross, year):
    """Employer SUTA, employee leave and employer leave for this period.

    Uses only the researched 2026 rows in state_payroll_taxes. SUTA and leave amounts are
    incremental on year-to-date state wages, so wage bases and annual caps stop at the
    published limit. State cost wages use gross wages; no pretax reduction is assumed because
    the source rows do not state one.
    """
    if not _state_costs_enabled(e):
        return Decimal("0.00"), Decimal("0.00"), Decimal("0.00")
    if not isinstance(e.include_state_costs, bool):
        raise PayrollV1Error(f"{e.employee_id}: include_state_costs must be true or false")
    if year != 2026:
        raise PayrollV1Error(f"{e.employee_id}: state payroll cost reference data is for 2026 only; "
                             f"{year} is not sourced")
    rule = reference(e.state)
    if rule is None:
        raise PayrollV1Error(f"{e.employee_id}: state payroll cost reference has no row for {e.state!r}")
    if e.employer_size not in EMPLOYER_SIZES:
        raise PayrollV1Error(f"{e.employee_id}: employer_size must be standard, small or exempt")
    prior = _state_amount(e.prior_state_wages, f"{e.employee_id}: prior_state_wages")
    try:
        suta_before = suta_tax(e.state, prior, e.suta_rate, e.suta_construction)
        suta_after = suta_tax(e.state, prior + gross, e.suta_rate, e.suta_construction)
        suta = suta_after["tax"] - suta_before["tax"]
        leave_before = leave_taxes(e.state, prior, e.employer_size)
        leave_after = leave_taxes(e.state, prior + gross, e.employer_size)
    except StatePayrollError as error:
        raise PayrollV1Error(f"{e.employee_id}: {error}") from None
    prior_leave = _prior_leave_map(e.prior_leave_employee, rule["programs"], e.employee_id)
    leave_employee = Decimal("0.00")
    leave_employer = Decimal("0.00")
    for before, after in zip(leave_before, leave_after):
        name = after["program"]
        employee_part = after["employee_tax"] - before["employee_tax"]
        cap = after.get("employee_cap_annual")
        if cap is not None:
            remaining = max(Decimal("0"), Decimal(cap) - prior_leave.get(name, Decimal("0")))
            employee_part = min(employee_part, remaining)
        leave_employee += max(Decimal("0"), employee_part)
        leave_employer += max(Decimal("0"), after["employer_tax"] - before["employer_tax"])
    return _q(max(Decimal("0"), suta)), _q(leave_employee), _q(leave_employer)


def employee_result(e, year, rules):
    gross = _gross(e)
    pretax = sum((a for _, a in e.pretax), Decimal("0"))
    posttax = sum((a for _, a in e.posttax), Decimal("0"))
    fica_wages = gross - pretax
    if fica_wages < 0:
        raise PayrollV1Error(f"{e.employee_id}: deductions exceed gross pay")
    income = _income_tax(e, fica_wages, year)
    state = _state_tax(e, rules, fica_wages, year)
    suta, leave_employee, leave_employer = state_cost_amounts(e, gross, year)
    try:
        view = payroll_cost_view(fica_wages, year, e.prior_ss, e.prior_medicare, e.prior_futa, income,
                                 Decimal("0"))
    except PayrollError as error:
        raise PayrollV1Error(str(error)) from error
    employee_taxes = income + view["ss_employee"] + view["medicare_employee"] + view["additional_medicare_employee"]
    net = gross - pretax - posttax - employee_taxes - state - leave_employee
    if net < 0:
        raise PayrollV1Error(f"{e.employee_id}: net pay would be negative")
    return EmployeeResult(e.employee_id, e.name, e.state, gross, pretax, posttax, fica_wages, income, state,
                          view["ss_employee"], view["medicare_employee"], view["additional_medicare_employee"],
                          view["ss_employer"], view["medicare_employer"], view["futa_employer"], net,
                          suta, leave_employee, leave_employer)


@dataclass(frozen=True)
class PayRun:
    run_id: str
    pay_date: date
    year: int
    preparer: str
    status: str
    approver: str
    results: tuple
    journal_status: str = "pending native"  # becomes "posted native" only after a native post succeeds
    native_transaction_id: str = ""
    kind: str = "payroll"  # payroll, reversal, or correction
    reversal_of: str = ""
    replaces_run_id: str = ""
    reversed_by: str = ""
    replaced_by: str = ""
    reason: str = ""


def run_payroll(run_id, pay_date, employees, preparer, year, rules):
    if not preparer or not preparer.strip():
        raise PayrollV1Error("a preparer is required")
    if not employees:
        raise PayrollV1Error("the run has no employees")
    results = tuple(employee_result(e, year, rules) for e in employees)
    return PayRun(run_id, pay_date, year, preparer.strip(), "draft", "", results)


def approve_run(run, approver):
    if run.status != "draft":
        raise PayrollV1Error(f"only a draft run can be approved; this run is {run.status}")
    if not approver or not approver.strip():
        raise PayrollV1Error("approval requires a named approver")
    if approver.strip() == run.preparer:
        raise PayrollV1Error("the preparer cannot approve their own pay run")
    return replace(run, status="approved", approver=approver.strip())


def negate_result(result):
    """Negative money values for a reversal run; non-money fields are copied unchanged."""
    return replace(result, **{key: -getattr(result, key) for key in _RESULT_MONEY})


def reversal_run(original, approver, reason, *, reversal_date=None):
    """Build an approved run that posts the exact negative of a saved run.
    The approver must be named and must differ from the original preparer and approver."""
    if original.kind not in ("payroll", "correction"):
        raise PayrollV1Error("only an original pay run or correction can be reversed")
    if original.status != "approved":
        raise PayrollV1Error(f"only an approved run can be reversed; this run is {original.status}")
    if not approver or not approver.strip():
        raise PayrollV1Error("a reversal requires a named approver")
    actor = approver.strip()
    if actor == original.preparer:
        raise PayrollV1Error("the preparer cannot approve a reversal of their own pay run")
    if actor == original.approver:
        raise PayrollV1Error("the reversal needs a different approver from the original run")
    if not reason or not reason.strip():
        raise PayrollV1Error("a reversal requires a reason")
    if reversal_date is None:
        reversal_date = original.pay_date
    if not isinstance(reversal_date, date):
        raise PayrollV1Error("the reversal date must be a date")
    return PayRun(f"{original.run_id}-R", reversal_date, original.year, original.preparer,
                  "approved", actor, tuple(negate_result(r) for r in original.results),
                  kind="reversal", reversal_of=original.run_id, reason=reason.strip())


def correction_run(original, results, preparer, reason):
    """Build a draft replacement run for an approved original. It must be approved separately."""
    if original.kind not in ("payroll", "correction"):
        raise PayrollV1Error("only an original pay run or correction can be corrected")
    if original.status != "approved":
        raise PayrollV1Error(f"only an approved run can be corrected; this run is {original.status}")
    if not preparer or not preparer.strip():
        raise PayrollV1Error("a correction replacement needs a named preparer")
    if not reason or not reason.strip():
        raise PayrollV1Error("a correction requires a reason")
    if not results or not all(isinstance(r, EmployeeResult) for r in results):
        raise PayrollV1Error("a correction replacement needs employee results")
    return PayRun(f"{original.run_id}-C", original.pay_date, original.year, preparer.strip(), "draft",
                  "", tuple(results), kind="correction", reversal_of=original.run_id,
                  replaces_run_id=original.run_id, reason=reason.strip())


def journal_for_run(run, accounts):
    if run.status != "approved":
        raise PayrollV1Error(f"the journal needs an approved run; this run is {run.status}")
    missing = [role.label for role in PAYROLL_ROLES if role.key not in accounts]
    if missing:
        raise PayrollV1Error(f"missing journal accounts: {', '.join(missing)}")
    r = run.results
    gross = sum((x.gross for x in r), Decimal("0"))
    pretax = sum((x.pretax for x in r), Decimal("0"))
    posttax = sum((x.posttax for x in r), Decimal("0"))
    income = sum((x.income_tax + x.state_income_tax for x in r), Decimal("0"))
    ee_fica = sum((x.ss_employee + x.medicare_employee + x.additional_medicare for x in r), Decimal("0"))
    er_fica = sum((x.ss_employer + x.medicare_employer for x in r), Decimal("0"))
    futa = sum((x.futa_employer for x in r), Decimal("0"))
    suta = sum((x.suta_employer for x in r), Decimal("0"))
    leave_employee = sum((x.leave_employee for x in r), Decimal("0"))
    leave_employer = sum((x.leave_employer for x in r), Decimal("0"))
    net = sum((x.net_pay for x in r), Decimal("0"))
    optional_missing = []
    if suta != 0 and not accounts.get("state_unemployment"):
        optional_missing.append("state_unemployment")
    if (leave_employee + leave_employer) != 0 and not accounts.get("state_leave"):
        optional_missing.append("state_leave")
    if optional_missing:
        raise PayrollV1Error(f"missing state payroll journal accounts: {', '.join(optional_missing)}")
    raw = (
        (accounts["wages"], gross),
        (accounts["employer_tax"], er_fica + futa + suta + leave_employer),
        (accounts["withholding"], -income),
        (accounts["fica"], -(ee_fica + er_fica)),
        (accounts["futa"], -futa),
        (accounts["deductions"], -(pretax + posttax)),
        (accounts["net_pay"], -net),
        (accounts.get("state_unemployment"), -suta),
        (accounts.get("state_leave"), -(leave_employee + leave_employer)),
    )
    lines = tuple((a, v) for a, v in raw if v != 0)
    check = validate_payroll_journal(lines)
    return FlowJournal(lines, check.balanced, check.posting_status)


_RESULT_MONEY = ("gross", "pretax", "posttax", "fica_wages", "income_tax", "state_income_tax", "ss_employee",
                 "medicare_employee", "additional_medicare", "ss_employer", "medicare_employer",
                 "futa_employer", "net_pay", "suta_employer", "leave_employee", "leave_employer")


def result_to_dict(result):
    out = {"employee_id": result.employee_id, "name": result.name, "state": result.state}
    for key in _RESULT_MONEY:
        out[key] = str(getattr(result, key))
    return out


def result_from_dict(data):
    values = {key: Decimal(data.get(key, "0")) for key in _RESULT_MONEY}
    return EmployeeResult(data["employee_id"], data["name"], data["state"], **values)


def pay_run_to_dict(run):
    out = {"run_id": run.run_id, "pay_date": run.pay_date.isoformat(), "year": run.year,
           "preparer": run.preparer, "status": run.status, "approver": run.approver,
           "results": [result_to_dict(r) for r in run.results],
           "journal_status": run.journal_status, "native_transaction_id": run.native_transaction_id}
    for key in ("kind", "reversal_of", "replaces_run_id", "reversed_by", "replaced_by", "reason"):
        value = getattr(run, key)
        if value:
            out[key] = value
    return out


def pay_run_from_dict(data):
    return PayRun(data["run_id"], date.fromisoformat(data["pay_date"]), data["year"], data["preparer"],
                  data["status"], data["approver"], tuple(result_from_dict(r) for r in data["results"]),
                  data.get("journal_status", "pending native"), data.get("native_transaction_id", ""),
                  data.get("kind", "payroll"), data.get("reversal_of", ""),
                  data.get("replaces_run_id", ""), data.get("reversed_by", ""),
                  data.get("replaced_by", ""), data.get("reason", ""))
