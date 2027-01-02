"""v1 payroll slice: gross and net per employee, federal taxes per run, approval and a journal
that is validated and posted through payroll_posting.py; a run stays "pending native" until a native post succeeds.

Federal income tax follows Pub 15-T 2026 Worksheet 1A (read in full). Standard withholding and
the Social Security wage base come from tax_rules.py.

Two kinds of pre-tax deduction are kept apart (IRS Pub. 15, section 15, read 2026-12-23):
- pretax: benefits under a section 125 cafeteria plan, such as health insurance. Exempt from income tax
  withholding, Social Security, Medicare and FUTA.
- hsa: the employee's health savings account contributions through a cafeteria plan. Exempt like other section
  125 amounts, except that California taxes them for income tax and unemployment (EDD DE 231TP, November 2026).
- retirement: traditional 401(k), 403(b) or SIMPLE IRA deferrals (retirement_plan says which; New Jersey excludes
  only 401(k)). Exempt from income tax withholding, but taxable for Social Security,
  Medicare and FUTA, and treated the same way for state unemployment.
State income tax follows the federal treatment except where a state's own guide was read to say otherwise:
Pennsylvania taxes 401(k) deferrals (REV-415); New Jersey excludes them but taxes salary-reduction cafeteria plan
amounts (NJ-WT, September 2025). An employer match is an employer cost and changes no tax.
- roth: designated Roth deferrals to the same plan. After tax: they stay in boxes 1, 3 and 5 and only lower net pay
  (2026 W-2 instructions, Special Reporting Situations: box 12 code AA for 401(k), BB for 403(b), S for a SIMPLE IRA).
- employer_hsa: the employer's own HSA contribution, treated as excludable (an amount over the employee's annual limit
  is not, and Aera does not check that limit). An employer cost that changes no federal tax; box 12 code W with the
  employee's HSA. California, New Jersey and Pennsylvania treat HSAs their own way, so employer HSA amounts there are
  refused until their guides are read for it.
- HSA limits: employee plus employer HSA contributions through payroll may not pass the year's limit for the
  person's coverage (2026: $4,400 self-only, $8,750 family, Rev. Proc. 2025-19), plus $1,000 for someone 55 or older
  by the end of the year (IRC 223(b)(3); Pub. 969). A run with HSA amounts needs the coverage type. Months without
  coverage and contributions made outside payroll are not checked. A state
with an income tax refuses the run; a no-income-tax state needs a confirmed primary source.
"""
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from aera import state_programs, state_unemployment, state_withholding
from aera.payroll import PayrollError, payroll_cost_view
from aera.payroll_roles import PAYROLL_ROLES
from aera.payroll_flow import FlowJournal
from aera.payroll_records import validate_payroll_journal
from aera.tax_rules import (STANDARD_WITHHOLDING, annual_percentage_tax, get_year,
                            no_wage_tax_confirmations)

CENT = Decimal("0.01")
# v1 scope list of no-wage-income-tax states. Only states in tax_rules.NO_WAGE_TAX_CONFIRMED_SOURCES
# are confirmed from a primary source; the rest refuse the run.
NO_WAGE_INCOME_TAX_STATES = ("AK", "FL", "NV", "NH", "SD", "TN", "TX", "WA", "WY")
FILING_STATUSES = ("single", "married", "head_of_household")  # married means Married Filing Jointly
# The entry screens ask for single, mfj, mfs or hoh. Married filing separately uses the single schedules (Pub. 15-T).
FILING_ALIASES = {"mfj": "married", "mfs": "single", "hoh": "head_of_household"}
JOURNAL_KEYS = ("wages", "employer_tax", "withholding", "state_withholding", "medicare", "fica", "futa", "suta", "deductions", "benefits", "net_pay")
OPTIONAL_KEYS = ("suta", "benefits", "state_withholding", "medicare")  # needed only by a run that uses them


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
    state_allowances: dict | None = None  # state certificate answers, see aera.state_withholding
    suta_rate: Decimal | None = None  # the employer's assigned state unemployment rate, percent
    prior_suta: Decimal = Decimal("0")  # wages already paid this year in this state
    retirement: Decimal = Decimal("0")  # traditional 401(k), 403(b) or SIMPLE deferral this pay
    employer_match: Decimal = Decimal("0")  # employer's own contribution this pay
    retirement_plan: str = "401k"
    hsa: Decimal = Decimal("0")
    suta_wage_base: Decimal | None = None  # only where the employer's base differs (MI, NE, RI)
    roth: Decimal = Decimal("0")  # designated Roth deferral to the same plan, after tax
    employer_hsa: Decimal = Decimal("0")  # employer's own HSA contribution
    hsa_coverage: str = ""  # "self" or "family"; needed when there are HSA amounts
    hsa_catch_up: bool = False  # 55 or older by the end of the year
    prior_hsa: Decimal = Decimal("0")  # employee and employer HSA amounts already paid through payroll this year
    hsa_months: int = 12  # months this year with HSA-eligible coverage on the first day of the month
    hsa_outside: Decimal = Decimal("0")  # HSA contributions made this year outside this payroll
    training_rate: Decimal | None = None  # second employer rate, see SECOND_RATE_STATES, percent
    employer_size: int | None = None  # headcount as the state's paid leave program counts it
    program_exempt: tuple = ()  # state program codes that do not apply, see aera.state_programs
    mn_small_rate: bool = False  # Minnesota approved small-employer premium rate
    prior_deferrals: Decimal = Decimal("0")  # 401(k)/403(b)/SIMPLE and Roth deferrals already made this year
    deferral_catch_up: str = ""  # "50" for age 50 or older, "60" for ages 60 to 63
    suta_status: str = ""  # "exempt: reason" or "reimbursing: reason"; empty means contributory
    # Wages earned in other states this pay: ((state, percent of this pay's wages, state certificate answers), ...).
    # The rest stays in `state`, which also keeps unemployment (one state covers a worker's wages).
    other_states: tuple = ()
    bonus: Decimal = Decimal("0")  # supplemental pay on top of regular pay, federal tax at the flat rate
    period_start: str = ""  # first and last day of the pay period, YYYY-MM-DD; used for worker counts
    period_end: str = ""
    tips_paid: Decimal = Decimal("0")  # tips the employer pays out with this check (charged tips)
    tips_kept: Decimal = Decimal("0")  # cash tips the employee already has and reported: taxed, not paid again
    tip_code: str = ""  # Treasury Tipped Occupation Code, three digits (Form W-2 box 14b)
    local_name: str = ""  # city, county or district whose tax this is (Form W-2 box 20)
    local_rate: Decimal | None = None  # percent, from the locality's own notice
    local_exemption: Decimal = Decimal("0")  # amount of each pay the locality does not tax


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
    suta_figured: bool = False  # False when no employer rate was entered; nothing is assumed
    retirement: Decimal = Decimal("0.00")
    employer_match: Decimal = Decimal("0.00")
    retirement_plan: str = "401k"
    hsa: Decimal = Decimal("0.00")
    roth: Decimal = Decimal("0.00")
    employer_hsa: Decimal = Decimal("0.00")
    training_employer: Decimal = Decimal("0.00")
    # What the wage bases were worked from. None on runs saved before these were recorded.
    prior_ss: Decimal | None = None
    prior_medicare: Decimal | None = None
    prior_futa: Decimal | None = None
    prior_suta: Decimal | None = None
    suta_wages: Decimal | None = None
    suta_wage_base: Decimal | None = None
    programs: tuple = ()  # (code, employee amount, employer amount or None when unresolved)
    prior_deferrals: Decimal | None = None
    suta_status: str | None = None
    period: str | None = None  # "first..last" day of the pay period
    overtime_premium: Decimal | None = None  # half-time part of overtime pay
    local_name: str | None = None
    local_wages: Decimal | None = None
    local_tax: Decimal | None = None
    tips: Decimal | None = None  # all tips, part of gross
    tips_kept: Decimal | None = None
    tip_code: str | None = None
    opening: bool = False  # totals from before this company file; forms only, never posted or saved as a run
    hours: Decimal | None = None  # hours worked, kept for tipped hourly employees (Form 8846)
    # A pay split between states: ((state, state wages, state tax withheld), ...), the main state first. Empty when the
    # whole pay is in `state`. state_income_tax is then the total of all of them.
    state_splits: tuple = ()

    @property
    def programs_employee(self):
        return sum((row[1] for row in self.programs), Decimal("0.00"))

    @property
    def programs_employer(self):
        return sum((row[2] for row in self.programs if row[2] is not None), Decimal("0.00"))

    @property
    def income_wages(self):
        """Wages for federal income tax (Form W-2 box 1)."""
        return self.fica_wages - self.retirement

    @property
    def state_wages(self):
        """Wages of the main state (its share alone when the pay is split)."""
        if self.state_splits:
            return self.state_splits[0][1]
        return state_wages(self.state, self.gross, self.pretax, self.retirement, self.hsa, self.retirement_plan,
                           self.employer_hsa)

    @property
    def state_lines(self):
        """((state, wages, tax), ...) for every state in this pay, for W-2 boxes 15 to 17."""
        return self.state_splits or ((self.state, self.state_wages, self.state_income_tax),)


RETIREMENT_PLANS = {"401k": ("401(k)", "D"), "403b": ("403(b)", "E"), "simple": ("SIMPLE IRA", "S")}
ROTH_CODES = {"401k": "AA", "403b": "BB", "simple": "S"}  # 2026 General Instructions for Forms W-2 and W-3
# Pennsylvania excludes employer HSA contributions from compensation (letter ruling PIT-06-005) and from
# unemployment wages (UC Law section 4(x)(2)). New Jersey's treatment has not been confirmed.
OWN_HSA_RULES = ("NJ",)
HSA_LIMITS = {2026: {"self": Decimal("4400"), "family": Decimal("8750")},  # Rev. Proc. 2025-19, section 2.02
              2027: {"self": Decimal("4500"), "family": Decimal("9000")}}  # Rev. Proc. 2026-24
HSA_CATCH_UP = Decimal("1000")  # IRC 223(b)(3)(B)


def check_hsa_limit(e, year):
    """Refuse an HSA amount that would take this year's payroll HSA total past the person's limit."""
    total = e.hsa + e.employer_hsa
    if not total:
        return
    if year not in HSA_LIMITS:
        raise PayrollV1Error(f"{e.employee_id}: HSA limits for {year} are not entered; run refused")
    if e.hsa_coverage not in HSA_LIMITS[year]:
        raise PayrollV1Error(f"{e.employee_id}: say whether the HSA coverage is self-only or family; run refused")
    if not isinstance(e.hsa_months, int) or not 1 <= e.hsa_months <= 12:
        raise PayrollV1Error(f"{e.employee_id}: months with HSA coverage must be 1 to 12; run refused")
    # IRC 223(b)(2) and (3): one-twelfth of the yearly limit for each month eligible on its first day (Pub. 969).
    limit = _q((HSA_LIMITS[year][e.hsa_coverage] + (HSA_CATCH_UP if e.hsa_catch_up else 0)) * e.hsa_months / 12)
    if e.prior_hsa < 0 or e.hsa_outside < 0:
        raise PayrollV1Error(f"{e.employee_id}: HSA amounts already paid cannot be negative")
    already = e.prior_hsa + e.hsa_outside
    if already + total > limit:
        partial = (f" for {e.hsa_months} month(s) of coverage; if they are covered on December 1, the last-month "
                   "rule may allow the full year (enter 12 months to use it)") if e.hsa_months < 12 else ""
        raise PayrollV1Error(f"{e.employee_id}: this pay's HSA amounts would bring the year to "
                             f"{_q(already + total)}, over the {year} limit of {_q(limit)}{partial} "
                             f"({_q(max(limit - already, Decimal('0')))} is left); run refused")


# 2026 elective deferral limits, IRS news release "401(k) limit increases to $24,500 for 2026" (read 2026-12-27):
# (limit, age 50 catch-up, ages 60-63 catch-up). The higher figures some SIMPLE plans may use are not applied.
DEFERRAL_LIMITS_2026 = {"401k": (Decimal("24500"), Decimal("8000"), Decimal("11250")),
                        "403b": (Decimal("24500"), Decimal("8000"), Decimal("11250")),
                        "simple": (Decimal("17000"), Decimal("4000"), Decimal("5250"))}


# 2027: IRS Notice 2026-66.
DEFERRAL_LIMITS = {2026: DEFERRAL_LIMITS_2026,
                   2027: {"401k": (Decimal("25500"), Decimal("8500"), Decimal("11750")),
                          "403b": (Decimal("25500"), Decimal("8500"), Decimal("11750")),
                          "simple": (Decimal("17500"), Decimal("4000"), Decimal("5250"))}}


def check_deferral_limit(e, year):
    this_pay = e.retirement + e.roth
    if year not in DEFERRAL_LIMITS or not this_pay:
        return
    if e.deferral_catch_up not in ("", "50", "60"):
        raise PayrollV1Error(f"{e.employee_id}: the catch-up entry must be 50, 60 (ages 60 to 63) or blank")
    base, at_50, at_60 = DEFERRAL_LIMITS[year][e.retirement_plan]
    limit = base + {"": 0, "50": at_50, "60": at_60}[e.deferral_catch_up]
    if e.prior_deferrals + this_pay > limit:
        raise PayrollV1Error(f"{e.employee_id}: this pay would bring {year} retirement deferrals to "
                             f"{_q(e.prior_deferrals + this_pay)}, over the limit of {_q(limit)}; run refused")


def state_wages(state, gross, pretax, retirement, hsa=Decimal("0"), plan="401k", employer_hsa=Decimal("0")):
    if state == "PA":
        return gross - pretax - hsa
    if state == "NJ":
        return gross - (retirement if plan == "401k" else 0)
    if state == "CA":
        # DE 231TP (Rev. 2, 11-26): HSA contributions, the employer's too, are California wages.
        return gross - pretax - retirement + employer_hsa
    return gross - pretax - hsa - retirement


def _gross(e):
    if e.salary is not None:
        return _q(Decimal(e.salary))
    if e.hourly_rate is None or e.regular_hours is None:
        raise PayrollV1Error("hourly employees need hours and a rate; salaried employees need a salary")
    rate = Decimal(e.hourly_rate)
    regular = min(Decimal(e.regular_hours), e.overtime_threshold)
    overtime = max(Decimal(e.regular_hours) - e.overtime_threshold, Decimal("0")) + Decimal(e.overtime_hours)
    return _q(regular * rate + overtime * rate * e.overtime_multiplier)


def _overtime_premium(e):
    """The half-time part of overtime pay: the qualified overtime compensation of Form W-2 box 12 code TT."""
    if e.salary is not None or not e.hourly_rate:
        return Decimal("0.00")
    hours = max(Decimal(e.regular_hours) - e.overtime_threshold, Decimal("0")) + Decimal(e.overtime_hours)
    extra = max(Decimal("0"), min(Decimal(e.overtime_multiplier) - 1, Decimal("0.5")))
    return _q(hours * Decimal(e.hourly_rate) * extra)


def _income_tax(e, wages, year):
    if e.w4 is None:
        raise PayrollV1Error(f"{e.employee_id}: Form W-4 Step 2-4 inputs are required before income tax can be figured")
    status = FILING_ALIASES.get(e.filing_status, e.filing_status)
    if status not in FILING_STATUSES:
        raise PayrollV1Error(f"{e.employee_id}: filing status {e.filing_status!r} is not supported in v1")
    get_year(year)
    standard = Decimal("0") if e.w4.step2_box else STANDARD_WITHHOLDING[year][status]
    periods = Decimal(e.pay_periods)
    annual = wages * periods
    adjusted = max(Decimal("0"), annual + e.w4.step4a - (e.w4.step4b + standard))
    schedule = "checkbox" if e.w4.step2_box else "standard"
    tentative_per_period = annual_percentage_tax(adjusted, status, schedule, year) / periods
    credit = e.w4.step3 / periods
    per_period = max(Decimal("0"), tentative_per_period - credit)
    return _q(per_period + e.w4.step4c)


def _state_splits(e, rules, gross, pretax, year, pay_date, federal, fica):
    """Each state's share of this pay's state wages and the tax withheld on it, worked as that state's own
    withholding on its share. Residence-state credits for tax paid to another state are not figured."""
    if not e.other_states:
        return ()
    shares, seen = [], {e.state}
    for entry in e.other_states:
        try:
            code, percent, answers = entry
            percent = Decimal(str(percent))
        except (TypeError, ValueError, ArithmeticError):
            raise PayrollV1Error(f"{e.employee_id}: each other state needs a state code, a percent and its "
                                 "certificate answers; run refused") from None
        code = str(code).strip().upper()
        if code in seen:
            raise PayrollV1Error(f"{e.employee_id}: {code} is listed twice in the state split; run refused")
        if not 0 < percent < 100:
            raise PayrollV1Error(f"{e.employee_id}: a state's share must be more than 0 and less than 100 percent")
        seen.add(code)
        shares.append((code, percent, answers))
    main = Decimal("100") - sum((p for _c, p, _a in shares), Decimal("0"))
    if main <= 0:
        raise PayrollV1Error(f"{e.employee_id}: the other states' shares leave nothing for {e.state}; run refused")
    base = lambda code: state_wages(code, gross, pretax, e.retirement, e.hsa, e.retirement_plan, e.employer_hsa)
    rows = [(code, answers, _q(base(code) * percent / Decimal("100")))
            for code, percent, answers in [(e.state, main, e.state_allowances)] + shares]
    if len({base(code) for code, *_ in rows}) == 1:  # one base: the rounding cents go to the main state
        rows[0] = (rows[0][0], rows[0][1], base(e.state) - sum((w for *_x, w in rows[1:]), Decimal("0")))
    result = []
    for code, answers, wages in rows:
        part = replace(e, state=code, state_allowances=answers)
        result.append((code, wages, _state_tax(part, rules, wages, year, pay_date, federal, fica)))
    return tuple(result)


def _state_tax(e, rules, wages, year, pay_date, federal, fica):
    if e.state in state_withholding.SUPPORTED:
        try:
            answers = e.state_allowances
            if e.state == "MA":
                # Circular M: this pay's FICA is deductible until $2,000 has been used this year.
                used = (min(e.prior_ss, get_year(year).ss_wage_base) * Decimal("0.062")
                        + e.prior_medicare * Decimal("0.0145"))
                answers = dict(answers or {}, fica_now=str(fica), fica_used=str(_q(min(used, Decimal("2000")))))
            return state_withholding.withholding(e.state, wages, e.pay_periods, answers,
                                                 e.filing_status, pay_date, federal)
        except state_withholding.StateWithholdingError as error:
            raise PayrollV1Error(f"{e.employee_id}: {error}; run refused") from None
    if e.state not in NO_WAGE_INCOME_TAX_STATES:
        raise PayrollV1Error(f"{e.employee_id}: state income tax withholding for {e.state} is not in v1; run refused")
    if e.state not in rules.confirmed:
        raise PayrollV1Error(f"{e.employee_id}: {e.state} has no wage income tax, but its primary source is not "
                             "confirmed by a full read; run blocked, value not assumed to be zero")
    return Decimal("0.00")


# Publication 15 (2026) section 7: supplemental wages identified separately may be withheld at a flat 22%, when
# income tax was withheld from the employee's regular wages this year or last. States with their own supplemental
# rules are not read, so a bonus is taken only where there is no wage income tax, or in Pennsylvania (one flat rate).
SUPPLEMENTAL_RATE = Decimal("0.22")
SUPPLEMENTAL_LIMIT = Decimal("1000000")  # above this the excess is withheld at 37%, which is not tracked here


# A second employer contribution on the unemployment wage base, at the rate the employer gives: Mississippi workforce
# training, California Employment Training Tax, Rhode Island Job Development Fund (0.21% for 2026, dlt.ri.gov) and
# New Jersey employer temporary disability (the rate on the employer's own notice).
SECOND_RATE_STATES = {"MS": "Training contribution", "CA": "Training contribution",
                      "RI": "Job Development Fund", "NJ": "Employer disability contribution"}


def _period_text(e):
    """"first..last" for the pay period, or None when neither day is given."""
    start, end = e.period_start.strip(), e.period_end.strip()
    if not start and not end:
        return None
    try:
        first, last = date.fromisoformat(start), date.fromisoformat(end)
    except ValueError:
        raise PayrollV1Error(f"{e.employee_id}: give both pay period days as YYYY-MM-DD") from None
    if last < first:
        raise PayrollV1Error(f"{e.employee_id}: the pay period ends before it starts")
    return f"{first.isoformat()}..{last.isoformat()}"


def workers_on_12th(results, year, month):
    """Employees whose recorded pay period includes the 12th of the month."""
    day = date(year, month, 12).isoformat()
    return len({r.employee_id for r in results
                if r.period and r.period.split("..")[0] <= day <= r.period.split("..")[1]})


def _local_tax(e, gross, pretax, retirement):
    """(name, local wages, tax) from the rate the employer gives, or (None, None, None).

    Local wages are gross pay less cafeteria and HSA deductions; Michigan cities also leave out traditional
    retirement deferrals. Each locality has its own rules: check them against its notice."""
    name = e.local_name.strip()
    if e.local_rate is None and not name:
        return None, None, None
    if e.local_rate is None or not name:
        raise PayrollV1Error(f"{e.employee_id}: give both the local tax name and its rate")
    rate, exempt = Decimal(e.local_rate), Decimal(e.local_exemption)
    if not 0 <= rate <= 10 or exempt < 0:
        raise PayrollV1Error(f"{e.employee_id}: a local rate is 0 to 10 percent and the exemption is not negative")
    wages = gross - pretax - e.hsa - (retirement if e.state == "MI" else 0)
    wages = max(Decimal("0.00"), _q(wages - exempt))
    return name, wages, _q(wages * rate / 100)


def employee_result(e, year, rules, pay_date=None):
    if e.bonus:
        if e.bonus < 0 or e.bonus > SUPPLEMENTAL_LIMIT:
            raise PayrollV1Error(f"{e.employee_id}: a bonus must be between 0 and {SUPPLEMENTAL_LIMIT:,}")
        if e.state not in NO_WAGE_INCOME_TAX_STATES and e.state != "PA":
            raise PayrollV1Error(f"{e.employee_id}: {e.state} bonus withholding rules are not in Aera; add the "
                                 "bonus to regular pay instead")
    regular_gross = _gross(e)
    if e.tips_paid < 0 or e.tips_kept < 0:
        raise PayrollV1Error(f"{e.employee_id}: tips cannot be negative")
    tips = _q(e.tips_paid + e.tips_kept)
    tip_code = e.tip_code.strip()
    if tip_code and not (len(tip_code) == 3 and tip_code.isdigit()):
        raise PayrollV1Error(f"{e.employee_id}: the tipped occupation code is three digits")
    gross = regular_gross + _q(e.bonus) + tips
    pretax = sum((a for _, a in e.pretax), Decimal("0"))
    posttax = sum((a for _, a in e.posttax), Decimal("0"))
    if e.retirement_plan not in RETIREMENT_PLANS:
        raise PayrollV1Error(f"{e.employee_id}: the retirement plan must be 401k, 403b or simple")
    if e.hsa < 0:
        raise PayrollV1Error(f"{e.employee_id}: HSA contributions cannot be negative")
    fica_wages = gross - pretax - e.hsa
    if e.retirement < 0 or e.employer_match < 0 or e.roth < 0:
        raise PayrollV1Error(f"{e.employee_id}: retirement amounts cannot be negative")
    if e.employer_hsa < 0:
        raise PayrollV1Error(f"{e.employee_id}: HSA contributions cannot be negative")
    if e.employer_hsa and e.state in OWN_HSA_RULES:
        raise PayrollV1Error(f"{e.employee_id}: {e.state} treats employer HSA contributions its own way, which Aera "
                             "has not confirmed yet; run refused")
    check_hsa_limit(e, year)
    check_deferral_limit(e, year)
    if fica_wages - e.retirement < 0:
        raise PayrollV1Error(f"{e.employee_id}: deductions exceed gross pay")
    taxable = fica_wages - e.retirement
    extra = min(_q(e.bonus), taxable)  # deductions come out of regular pay first
    regular = taxable - extra
    income = _income_tax(e, regular, year) if regular_gross or not e.bonus else Decimal("0.00")
    income += _q(extra * SUPPLEMENTAL_RATE)
    try:
        view = payroll_cost_view(fica_wages, year, e.prior_ss, e.prior_medicare, e.prior_futa, income,
                                 Decimal("0"))
    except PayrollError as error:
        raise PayrollV1Error(str(error)) from error
    fica_now = view["ss_employee"] + view["medicare_employee"]
    splits = _state_splits(e, rules, gross, pretax, year, pay_date, income, fica_now)
    if splits:
        state = sum((tax for _s, _w, tax in splits), Decimal("0.00"))
    else:
        state = _state_tax(e, rules, state_wages(e.state, gross, pretax, e.retirement, e.hsa, e.retirement_plan,
                                                 e.employer_hsa), year, pay_date, income, fica_now)
    employee_taxes = income + view["ss_employee"] + view["medicare_employee"] + view["additional_medicare_employee"]
    ca_hsa = e.hsa + e.employer_hsa if e.state == "CA" else Decimal("0")  # California taxes both
    programs = ()
    if year in (2026, 2027):
        covered = gross if e.state == "PA" else fica_wages + ca_hsa
        try:
            programs = state_programs.contributions(e.state, covered, e.prior_medicare, size=e.employer_size,
                                                    exempt=e.program_exempt, reduced_small_rate=e.mn_small_rate,
                                                  periods=e.pay_periods, year=year)
        except state_programs.StateProgramError as error:
            raise PayrollV1Error(f"{e.employee_id}: {error}") from None
    net = gross - pretax - e.hsa - e.retirement - e.roth - posttax - employee_taxes - state
    net -= sum((row[1] for row in programs), Decimal("0"))
    local_name, local_wages, local_tax = _local_tax(e, gross, pretax, e.retirement)
    net -= local_tax or Decimal("0")
    net -= _q(e.tips_kept)
    if net < 0:
        raise PayrollV1Error(f"{e.employee_id}: net pay would be negative")
    suta, figured = Decimal("0.00"), e.suta_rate is not None
    suta_status = e.suta_status.strip()
    if suta_status:
        kind, _, reason = suta_status.partition(":")
        if kind.strip().lower() not in ("exempt", "reimbursing") or not reason.strip():
            raise PayrollV1Error(f"{e.employee_id}: unemployment status must be 'exempt: reason' or "
                                 "'reimbursing: reason'")
        if e.suta_rate is not None or e.training_rate is not None:
            raise PayrollV1Error(f"{e.employee_id}: leave the unemployment rates blank for an exempt or "
                                 "reimbursing employee")
        figured = True
    training = Decimal("0.00")
    suta_wages = fica_wages + ca_hsa
    wage_base = e.suta_wage_base
    if wage_base is None and year == 2027:
        wage_base = state_unemployment.BASES_2027.get(e.state)
        if wage_base is None and (e.suta_rate is not None or e.training_rate is not None):
            raise PayrollV1Error(f"{e.employee_id}: enter the 2027 {e.state} unemployment wage base from the "
                                 "state's rate notice; run refused")
    if e.training_rate is not None and e.state not in SECOND_RATE_STATES:
        raise PayrollV1Error(f"{e.employee_id}: a second employer rate is only figured for "
                             f"{', '.join(sorted(SECOND_RATE_STATES))}")
    try:
        if e.suta_rate is not None:
            suta = state_unemployment.contribution(e.state, suta_wages, e.prior_suta, e.suta_rate,
                                                   wage_base=wage_base)[1]
        if e.training_rate is not None:
            training = state_unemployment.contribution(e.state, suta_wages, e.prior_suta, e.training_rate,
                                                       wage_base=wage_base)[1]
    except state_unemployment.UnemploymentError as error:
        raise PayrollV1Error(f"{e.employee_id}: {error}") from None
    return EmployeeResult(e.employee_id, e.name, e.state, gross, pretax, posttax, fica_wages, income, state,
                          view["ss_employee"], view["medicare_employee"], view["additional_medicare_employee"],
                          view["ss_employer"], view["medicare_employer"], view["futa_employer"], net, suta, figured,
                          _q(e.retirement), _q(e.employer_match), e.retirement_plan, _q(e.hsa), _q(e.roth),
                          _q(e.employer_hsa), training, e.prior_ss, e.prior_medicare, e.prior_futa, e.prior_suta,
                          suta_wages, wage_base, programs,
                          _q(e.prior_deferrals) if e.retirement or e.roth else None, suta_status or None,
                          _period_text(e), _overtime_premium(e) or None,
                          local_name, local_wages, local_tax, tips or None, _q(e.tips_kept) or None, tip_code or None,
                          hours=(Decimal(e.regular_hours) + Decimal(e.overtime_hours))
                          if tips and e.salary is None else None, state_splits=splits)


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


def run_payroll(run_id, pay_date, employees, preparer, year, rules):
    if not preparer or not preparer.strip():
        raise PayrollV1Error("a preparer is required")
    if not employees:
        raise PayrollV1Error("the run has no employees")
    results = tuple(employee_result(e, year, rules, pay_date) for e in employees)
    return PayRun(run_id, pay_date, year, preparer.strip(), "draft", "", results)


def approve_run(run, approver):
    if run.status != "draft":
        raise PayrollV1Error(f"only a draft run can be approved; this run is {run.status}")
    if run.year != run.pay_date.year:
        raise PayrollV1Error(f"{run.run_id} was figured with the wrong year's tax tables. Make a new pay run for "
                             "that pay date.")
    if not approver or not approver.strip():
        raise PayrollV1Error("approval requires a named approver")
    if approver.strip() == run.preparer:
        raise PayrollV1Error("the preparer cannot approve their own pay run")
    return PayRun(run.run_id, run.pay_date, run.year, run.preparer, "approved", approver.strip(), run.results)


def journal_for_run(run, accounts):
    if run.status != "approved":
        raise PayrollV1Error(f"the journal needs an approved run; this run is {run.status}")
    suta = sum((x.suta_employer + x.training_employer for x in run.results), Decimal("0"))
    match = sum((x.employer_match for x in run.results), Decimal("0"))
    retirement = sum((x.retirement for x in run.results), Decimal("0"))
    hsa = sum((x.hsa for x in run.results), Decimal("0"))
    roth = sum((x.roth for x in run.results), Decimal("0"))
    employer_hsa = sum((x.employer_hsa for x in run.results), Decimal("0"))
    programs_ee = sum((x.programs_employee for x in run.results), Decimal("0"))
    programs_er = sum((x.programs_employer for x in run.results), Decimal("0"))
    used = {"suta": suta, "benefits": match + employer_hsa}
    missing = [role.label for role in PAYROLL_ROLES
               if role.required and role.key not in accounts and used.get(role.key, True)]
    if missing:
        raise PayrollV1Error(f"missing journal accounts: {', '.join(missing)}")
    r = run.results
    gross = sum((x.gross for x in r), Decimal("0"))
    # Cash tips the employee already held are taxed but are not the employer's expense or payment.
    gross -= sum((x.tips_kept or 0 for x in r), Decimal("0"))
    pretax = sum((x.pretax for x in r), Decimal("0"))
    posttax = sum((x.posttax for x in r), Decimal("0"))
    income = sum((x.income_tax + x.state_income_tax + (x.local_tax or 0) for x in r), Decimal("0"))
    ee_fica = sum((x.ss_employee + x.medicare_employee + x.additional_medicare for x in r), Decimal("0"))
    er_fica = sum((x.ss_employer + x.medicare_employer for x in r), Decimal("0"))
    futa = sum((x.futa_employer for x in r), Decimal("0"))
    # State withholding and Medicare get their own liability accounts when those roles are mapped.
    state_income = sum((x.state_income_tax for x in r), Decimal("0")) if "state_withholding" in accounts else 0
    medicare = (sum((x.medicare_employee + x.additional_medicare + x.medicare_employer for x in r), Decimal("0"))
                if "medicare" in accounts else 0)
    net = sum((x.net_pay for x in r), Decimal("0"))
    raw = (
        (accounts["wages"], gross),
        (accounts["employer_tax"], er_fica + futa + suta + programs_er),
        (accounts["withholding"], -(income - state_income)),
        (accounts.get("state_withholding"), -state_income),
        (accounts["fica"], -(ee_fica + er_fica - medicare)),
        (accounts.get("medicare"), -medicare),
        (accounts["futa"], -futa),
        (accounts.get("suta"), -suta),
        (accounts.get("benefits"), match + employer_hsa),
        (accounts["deductions"], -(pretax + retirement + roth + posttax + match + employer_hsa + hsa + programs_ee + programs_er)),
        (accounts["net_pay"], -net),
    )
    lines = tuple((a, v) for a, v in raw if v != 0)
    check = validate_payroll_journal(lines)
    return FlowJournal(lines, check.balanced, check.posting_status)


_RESULT_MONEY = ("gross", "pretax", "posttax", "fica_wages", "income_tax", "state_income_tax", "ss_employee",
                 "medicare_employee", "additional_medicare", "ss_employer", "medicare_employer",
                 "futa_employer", "net_pay")
_RECORDED = ("prior_ss", "prior_medicare", "prior_futa", "prior_suta", "suta_wages", "suta_wage_base",
             "prior_deferrals", "overtime_premium", "local_wages", "local_tax", "tips", "tips_kept", "hours")


def result_to_dict(result):
    out = {"employee_id": result.employee_id, "name": result.name, "state": result.state}
    for key in _RESULT_MONEY:
        out[key] = str(getattr(result, key))
    out["suta_employer"] = str(result.suta_employer)
    out["suta_figured"] = result.suta_figured
    out["retirement"] = str(result.retirement)
    out["employer_match"] = str(result.employer_match)
    out["retirement_plan"] = result.retirement_plan
    out["hsa"] = str(result.hsa)
    if result.roth:
        out["roth"] = str(result.roth)
    if result.employer_hsa:
        out["employer_hsa"] = str(result.employer_hsa)
    if result.training_employer:
        out["training_employer"] = str(result.training_employer)
    if result.programs:
        out["programs"] = [[code, str(ee), None if er is None else str(er)] for code, ee, er in result.programs]
    if result.suta_status:
        out["suta_status"] = result.suta_status
    if result.period:
        out["period"] = result.period
    if result.tip_code:
        out["tip_code"] = result.tip_code
    if result.local_name:
        out["local_name"] = result.local_name
    for key in _RECORDED:
        if getattr(result, key) is not None:
            out[key] = str(getattr(result, key))
    if result.state_splits:
        out["state_splits"] = [[code, str(wages), str(tax)] for code, wages, tax in result.state_splits]
    return out


def result_from_dict(data):
    values = {key: Decimal(data[key]) for key in _RESULT_MONEY}
    return EmployeeResult(data["employee_id"], data["name"], data["state"], **values,
                          suta_employer=Decimal(data.get("suta_employer", "0.00")),
                          suta_figured=bool(data.get("suta_figured", False)),
                          retirement=Decimal(data.get("retirement", "0.00")),
                          employer_match=Decimal(data.get("employer_match", "0.00")),
                          retirement_plan=data.get("retirement_plan", "401k"), hsa=Decimal(data.get("hsa", "0.00")),
                          roth=Decimal(data.get("roth", "0.00")), employer_hsa=Decimal(data.get("employer_hsa", "0.00")),
                          training_employer=Decimal(data.get("training_employer", "0.00")),
                          **{key: Decimal(data[key]) for key in _RECORDED if key in data},
                          suta_status=data.get("suta_status"), period=data.get("period"), local_name=data.get("local_name"), tip_code=data.get("tip_code"),
                          programs=tuple((code, Decimal(ee), None if er is None else Decimal(er))
                                         for code, ee, er in data.get("programs", ())),
                          state_splits=tuple((code, Decimal(w), Decimal(t))
                                             for code, w, t in data.get("state_splits", ())))


def pay_run_to_dict(run):
    return {"run_id": run.run_id, "pay_date": run.pay_date.isoformat(), "year": run.year,
            "preparer": run.preparer, "status": run.status, "approver": run.approver,
            "results": [result_to_dict(r) for r in run.results],
            "journal_status": run.journal_status, "native_transaction_id": run.native_transaction_id}


def pay_run_from_dict(data):
    return PayRun(data["run_id"], date.fromisoformat(data["pay_date"]), data["year"], data["preparer"],
                  data["status"], data["approver"], tuple(result_from_dict(r) for r in data["results"]),
                  data.get("journal_status", "pending native"), data.get("native_transaction_id", ""))
