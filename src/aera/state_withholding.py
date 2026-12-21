"""2026 state income-tax withholding for employees, from official state sources.

Only states whose 2026 employer withholding formula was read from an official source are
listed. Each entry records the source URL and the read date. A state that is not listed
refuses with an error; its withholding is never assumed to be zero.

Methods:
- flat_rate: rate times wages for the pay period (Pennsylvania).
- flat_after_annual_deduction: annualize wages, subtract an annual deduction (an amount
  or a map by filing status), apply the rate, divide by pay periods (Kentucky, Colorado,
  Idaho, Louisiana).
- flat_after_allowances: annualize wages, subtract a standard deduction by filing status
  and an allowance amount per claimed allowance, apply the rate, divide by periods
  (North Carolina; rounded to the nearest whole dollar as the state instructs).
- flat_after_exemption: annualize wages, subtract a standard deduction and exemption by
  filing status, apply 0 percent to the first $10,000 of taxable income and 4.0 percent
  to the excess (Mississippi).
- flat_after_line_allowances: rate times (wages minus per-period allowance value),
  where the allowance is an annual amount per allowance divided by pay periods
  (Illinois: line 1 allowances at $2,925 and line 2 allowances at $1,000).

The amount is rounded half-up to cents, except North Carolina which is rounded half-up
to whole dollars. Nothing here is a filing or a tax return.
"""
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP

CHECKED = "2026-12-20"
CENT = Decimal("0.01")
DOLLAR = Decimal("1")


class StateWithholdingError(ValueError):
    """Refused with a reason. Nothing was calculated."""


@dataclass(frozen=True)
class StateRule:
    state: str
    name: str
    year: int
    method: str
    rate: Decimal
    source_url: str
    read_on: str
    note: str
    deduction: object = None  # annual amount, or a map by filing status
    exemption: object = None  # annual amount, or a map by filing status
    allowance: object = None  # annual amount per allowance
    allowance_line2: object = None  # Illinois line 2 annual amount per allowance
    zero_rate_band: Decimal = Decimal("0")  # annual taxable amount taxed at 0%
    rounding: str = "cent"  # "cent" or "dollar"
    filing_statuses: tuple = ("single", "married", "head_of_household")


# Filing status "married" means Married Filing Jointly.
_RULES = {
    "CO": StateRule(
        "CO", "Colorado", 2026, "flat_after_annual_deduction", Decimal("0.044"),
        "https://tax.colorado.gov/sites/default/files/documents/"
        "DR_1098_Colorado_Withholding_Worksheet_for_Employees.pdf",
        CHECKED,
        "2026 DR 1098 Colorado Withholding Worksheet for Employers: annualize Colorado wages, "
        "subtract $5,500 ($11,000 married filing jointly or qualifying surviving spouse), multiply "
        "by 4.40%, divide by pay periods. The worksheet does not state a separate rounding rule; "
        "Aera rounds half-up to cents. DR 0004 additional amounts and federal deductions are not modeled.",
        deduction={"single": Decimal("5500"), "married": Decimal("11000"),
                   "head_of_household": Decimal("5500")},
    ),
    "ID": StateRule(
        "ID", "Idaho", 2026, "flat_after_annual_deduction", Decimal("0.053"),
        "https://tax.idaho.gov/taxes/income-tax/withholding/computing",
        CHECKED,
        "Idaho State Tax Commission 2026 wage withholding: annualize wages, subtract the standard "
        "deduction ($16,100 single or head of household; $32,200 married), multiply by 5.3%, divide "
        "by pay periods, round to the nearest whole dollar. Extra withholding amounts are not modeled.",
        deduction={"single": Decimal("16100"), "married": Decimal("32200"),
                   "head_of_household": Decimal("16100")},
        rounding="dollar",
    ),
    "IL": StateRule(
        "IL", "Illinois", 2026, "flat_after_line_allowances", Decimal("0.0495"),
        "https://tax.illinois.gov/forms/withholding/currentyear/il-700-t-withholding-guide-tables.html",
        CHECKED,
        "Booklet IL-700-T (R-12/25) effective 2026-01-01: tax = 4.95% x (wages - ((Line 1 allowances x "
        "$2,925 + Line 2 allowances x $1,000) / pay periods)). Line 2 is the 65-or-older or blind allowance.",
        allowance=Decimal("2925"), allowance_line2=Decimal("1000"),
    ),
    "PA": StateRule(
        "PA", "Pennsylvania", 2026, "flat_rate", Decimal("0.0307"),
        "https://www.pa.gov/agencies/revenue/resources/tax-types-and-information/employer-withholding",
        CHECKED,
        "Pennsylvania Department of Revenue Employer Withholding: flat rate of 3.07 percent of "
        "compensation; no allowance is subtracted in the department's stated flat-rate method.",
    ),
    "KY": StateRule(
        "KY", "Kentucky", 2026, "flat_after_annual_deduction", Decimal("0.035"),
        "https://revenue.ky.gov/Forms/2026%20Withholding%20Formula.pdf",
        CHECKED,
        "2026 Kentucky Withholding Tax Formula (Form 42A003, 10-2025): annual wages minus the 2026 "
        "Kentucky standard deduction ($3,360), times 3.5%, divided by annual pay periods.",
        deduction=Decimal("3360"),
    ),
    "LA": StateRule(
        "LA", "Louisiana", 2026, "flat_after_annual_deduction", Decimal("0.0309"),
        "https://dam.ldr.la.gov/taxforms/R-1210-1-26.pdf",
        CHECKED,
        "Louisiana R-1210 (1/26) Withholding Tax Formula Method effective 2026-01-01: standard "
        "deduction $12,875 single or married filing separately; $25,750 married joint, qualifying "
        "surviving spouse or head of household. Apply 3.09% to annual wages after the standard "
        "deduction and divide by pay periods; R-1210 rounding is not stated here, so Aera rounds "
        "half-up to cents. Form R-1300 (L-4) additional deductions or credits are not modeled.",
        deduction={"single": Decimal("12875"), "married": Decimal("25750"),
                   "head_of_household": Decimal("25750")},
    ),
    "MI": StateRule(
        "MI", "Michigan", 2026, "flat_after_allowances", Decimal("0.0425"),
        "https://www.michigan.gov/taxes/-/media/Project/Websites/taxes/Forms/SUW/TY2026/"
        "446_Withholding-Guide_2026.pdf",
        CHECKED,
        "2026 Michigan Income Tax Withholding Guide (Form 446, Rev. 02-26): 4.25% of compensation "
        "after deducting the $5,900 personal and dependency exemption allowance per exemption claimed. "
        "Aera uses allowances as the exemption count; the guide does not state a rounding rule, so "
        "Aera rounds half-up to cents.",
        deduction=Decimal("0"), allowance=Decimal("5900"),
    ),
    "NC": StateRule(
        "NC", "North Carolina", 2026, "flat_after_allowances", Decimal("0.0409"),
        "https://www.ncdor.gov/taxes-forms/withholding-tax/withholding-tax-forms-and-instructions/"
        "income-tax-withholding-tables-and-instructions-employers",
        CHECKED,
        "2026 NC-30: 2026 individual rate 3.99% plus 0.1% withholding rate = 4.09%. Subtract the "
        "withholding standard deduction ($12,750 single or married; $19,125 head of household) and "
        "$2,500 per allowance, annualize, apply 4.09%, then round the per-period tax to the nearest "
        "whole dollar. The ncdor.gov link now serves the 2027 edition; the 2026 rate is from the "
        "2026 NC-30 and NCDOR's 2025 Personal Taxes Bulletin.",
        deduction={"single": Decimal("12750"), "married": Decimal("12750"),
                   "head_of_household": Decimal("19125")},
        allowance=Decimal("2500"), rounding="dollar",
    ),
    "MS": StateRule(
        "MS", "Mississippi", 2026, "flat_after_exemption", Decimal("0.04"),
        "https://www.dor.ms.gov/sites/default/files/tax-forms/business/89700251revised1.13.2026.pdf",
        CHECKED,
        "Mississippi 2026 withholding tables and employer instructions (revised 2026-01-13): "
        "standard deduction and exemption: single $2,300 + $6,000; head of family $3,400 + $9,500; "
        "married $4,600 + $12,000. Taxable income: first $10,000 at 0%, excess at 4.0%.",
        deduction={"single": Decimal("2300"), "married": Decimal("4600"),
                   "head_of_household": Decimal("3400")},
        exemption={"single": Decimal("6000"), "married": Decimal("12000"),
                   "head_of_household": Decimal("9500")},
        zero_rate_band=Decimal("10000"),
    ),
}

SUPPORTED_STATES = tuple(sorted(_RULES))


def rules(state):
    code = str(state).strip().upper() if isinstance(state, str) else ""
    if code not in _RULES:
        raise StateWithholdingError(
            f"state income tax withholding for {state!r} is not sourced for 2026; run refused")
    return _RULES[code]


def references():
    """All sourced rules in state order."""
    return tuple(_RULES[code] for code in SUPPORTED_STATES)


def _round(value, rule):
    if rule.rounding == "dollar":
        return value.quantize(DOLLAR, rounding=ROUND_HALF_UP)
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def _by_status(value, filing_status, label, state):
    if isinstance(value, dict):
        if filing_status not in value:
            raise StateWithholdingError(f"{state}: filing status {filing_status!r} is not supported")
        return value[filing_status]
    return value


def withholding(state, wages, pay_periods, filing_status="single", allowances=0,
                line2_allowances=0, year=2026):
    """2026 state income-tax withholding for one pay period, rounded per the state rule.

    wages is the state-taxable wage for the pay period (Decimal, zero or more). pay_periods is
    the number of pay periods in the year. allowances is the number of withholding allowances
    claimed on the employee's state certificate (IL line 1 or NC allowances); line2_allowances
    is Illinois Form IL-W-4 line 2 only. States whose stated formula has no allowance refuse a
    non-zero allowance count instead of silently ignoring it.
    """
    rule = rules(state)
    if year != rule.year:
        raise StateWithholdingError(f"{rule.state}: only {rule.year} rules are sourced; {year} is refused")
    try:
        wages = Decimal(wages)
    except (TypeError, ValueError, ArithmeticError):
        raise StateWithholdingError("wages must be a number") from None
    if not wages.is_finite() or wages < 0:
        raise StateWithholdingError("wages must be a zero or positive finite number")
    if type(pay_periods) is not int or pay_periods <= 0:
        raise StateWithholdingError("pay periods must be a positive whole number")
    if type(allowances) is not int or allowances < 0:
        raise StateWithholdingError("allowances must be a zero or positive whole number")
    if type(line2_allowances) is not int or line2_allowances < 0:
        raise StateWithholdingError("line 2 allowances must be a zero or positive whole number")
    if filing_status not in rule.filing_statuses:
        raise StateWithholdingError(f"{rule.state}: filing status must be one of {', '.join(rule.filing_statuses)}")
    periods = Decimal(pay_periods)

    if rule.method == "flat_rate":
        if allowances or line2_allowances:
            raise StateWithholdingError(f"{rule.state}: the flat-rate method has no allowance; use 0")
        tax = rule.rate * wages
    elif rule.method == "flat_after_annual_deduction":
        if allowances or line2_allowances:
            raise StateWithholdingError(f"{rule.state}: the 2026 formula has no allowance; use 0")
        annual = wages * periods
        deduction = _by_status(rule.deduction, filing_status, "deduction", rule.state)
        taxable = max(Decimal("0"), annual - deduction)
        tax = (taxable * rule.rate) / periods
    elif rule.method == "flat_after_allowances":
        if line2_allowances:
            raise StateWithholdingError(f"{rule.state}: only a single allowance count is used")
        annual = wages * periods
        deduction = _by_status(rule.deduction, filing_status, "deduction", rule.state)
        taxable = max(Decimal("0"), annual - deduction - rule.allowance * allowances)
        tax = (taxable * rule.rate) / periods
    elif rule.method == "flat_after_exemption":
        if allowances or line2_allowances:
            raise StateWithholdingError(f"{rule.state}: the 2026 table uses the filing-status "
                                        "exemption; extra allowances are not in this model")
        annual = wages * periods
        deduction = _by_status(rule.deduction, filing_status, "deduction", rule.state)
        exemption = _by_status(rule.exemption, filing_status, "exemption", rule.state)
        taxable = max(Decimal("0"), annual - deduction - exemption)
        taxed = max(Decimal("0"), taxable - rule.zero_rate_band)
        tax = (taxed * rule.rate) / periods
    elif rule.method == "flat_after_line_allowances":
        per_period = ((rule.allowance * allowances + rule.allowance_line2 * line2_allowances) / periods)
        tax = rule.rate * max(Decimal("0"), wages - per_period)
    else:  # pragma: no cover - data guard
        raise StateWithholdingError(f"{rule.state}: unknown method {rule.method!r}")
    return _round(tax, rule)


def describe(state):
    """Short multi-line reference text for one state."""
    rule = rules(state)
    lines = [f"{rule.name} ({rule.state}) {rule.year} employee income-tax withholding",
             f"Rate: {rule.rate * 100:.2f}%", f"Method: {rule.note}",
             f"Source: {rule.source_url}", f"Checked: {rule.read_on}"]
    return "\n".join(lines)
