"""Federal income tax withholding by the IRS percentage method (Pub. 15-T).

This follows Worksheet 1A, "Employer's Withholding Worksheet for Percentage
Method Tables for Automated Payroll Systems", and the Annual Percentage Method
tables of Publication 15-T (2026), for wages paid in calendar year 2026 only.
Any other year, a nonresident alien employee or an employee who claims exempt
is refused rather than guessed, because those need tables or steps that are not
loaded here.

Amounts are kept in cents: lines 2f, 2h and 3b are rounded to cents, half up.
Pub. 15-T also allows rounding wages or tax to whole dollars if used
consistently; that option is not applied.
"""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from types import MappingProxyType


class WithholdingError(ValueError):
    """Withholding inputs Aera cannot compute without guessing."""


PUB_15T_2026 = MappingProxyType({
    "source_id": "irs-pub-15-t-2026",
    "title": "Publication 15-T (2026), Federal Income Tax Withholding Methods",
    "url": "https://www.irs.gov/pub/irs-prior/p15t--2026.pdf",
    "retrieved_on": "2026-12-17",
    "year": 2026,
    # Worksheet 1A, line 1g, and line 1k.
    "step_1g": MappingProxyType({"married_jointly": Decimal("12900"), "other": Decimal("8600")}),
    "allowance": Decimal("4300"),
    # Worksheet 1A, Table 3.
    "pay_periods": MappingProxyType({"semiannual": 2, "quarterly": 4, "monthly": 12,
                                     "semimonthly": 24, "biweekly": 26, "weekly": 52,
                                     "daily": 260}),
    # 2026 Percentage Method Tables for Automated Payroll Systems: rows of
    # (column A at least, column C tentative amount, column D percent).
    # Column B is the next row's column A, and column E equals column A.
    "tables": MappingProxyType({
        "standard": MappingProxyType({
            "married_jointly": (("0", "0", "0"), ("19300", "0", "10"), ("44100", "2480", "12"),
                                ("120100", "11600", "22"), ("230700", "35932", "24"),
                                ("422850", "82048", "32"), ("531750", "116896", "35"),
                                ("788000", "206583.50", "37")),
            "single_or_separate": (("0", "0", "0"), ("7500", "0", "10"), ("19900", "1240", "12"),
                                   ("57900", "5800", "22"), ("113200", "17966", "24"),
                                   ("209275", "41024", "32"), ("263725", "58448", "35"),
                                   ("648100", "192979.25", "37")),
            "head_of_household": (("0", "0", "0"), ("15550", "0", "10"), ("33250", "1770", "12"),
                                  ("83000", "7740", "22"), ("121250", "16155", "24"),
                                  ("217300", "39207", "32"), ("271750", "56631", "35"),
                                  ("656150", "191171", "37")),
        }),
        "step2_checkbox": MappingProxyType({
            "married_jointly": (("0", "0", "0"), ("16100", "0", "10"), ("28500", "1240", "12"),
                                ("66500", "5800", "22"), ("121800", "17966", "24"),
                                ("217875", "41024", "32"), ("272325", "58448", "35"),
                                ("400450", "103291.75", "37")),
            "single_or_separate": (("0", "0", "0"), ("8050", "0", "10"), ("14250", "620", "12"),
                                   ("33250", "2900", "22"), ("60900", "8983", "24"),
                                   ("108938", "20512", "32"), ("136163", "29224", "35"),
                                   ("328350", "96489.63", "37")),
            "head_of_household": (("0", "0", "0"), ("12075", "0", "10"), ("20925", "885", "12"),
                                  ("45800", "3870", "22"), ("64925", "8077.50", "24"),
                                  ("112950", "19603.50", "32"), ("140175", "28315.50", "35"),
                                  ("332375", "95585.50", "37")),
        }),
    }),
})

_STATUSES = {"married_jointly", "single_or_separate", "head_of_household"}
_CENT = Decimal("0.01")


def _amount(value, label):
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise WithholdingError(f"{label} must be a decimal amount.")
    try:
        number = Decimal(str(value))
    except Exception as error:  # decimal.InvalidOperation
        raise WithholdingError(f"{label} must be a decimal amount.") from error
    if not number.is_finite() or number < 0 or number.quantize(_CENT) != number:
        raise WithholdingError(f"{label} must be a nonnegative cent amount.")
    return number


@dataclass(frozen=True)
class FormW4:
    """The withholding inputs from an employee's Form W-4.

    For a 2020 or later form, filing_status is Step 1(c), step2_checked is the
    Step 2 box and the step amounts are Steps 3, 4(a), 4(b) and 4(c). For a 2019
    or earlier form, filing_status is the line 3 marital status (married_jointly
    for "Married", single_or_separate otherwise), allowances is line 5 and
    extra_withholding is line 6.
    """
    form_year: int
    filing_status: str
    step2_checked: bool = False
    dependents_credit: str = "0"
    other_income: str = "0"
    deductions: str = "0"
    extra_withholding: str = "0"
    allowances: int | None = None
    claims_exempt: bool = False
    nonresident_alien: bool = False


def _checked_w4(w4):
    if not isinstance(w4, FormW4):
        raise WithholdingError("An employee Form W-4 record is required.")
    if type(w4.form_year) is not int or not 1987 <= w4.form_year <= 2026:
        raise WithholdingError("Form W-4 year must be a year up to 2026.")
    if w4.filing_status not in _STATUSES:
        raise WithholdingError("Form W-4 filing status is not one the 2026 tables cover.")
    if w4.claims_exempt:
        raise WithholdingError("An employee who claims exempt needs a separate exemption check; "
                               "Aera does not compute it yet.")
    if w4.nonresident_alien:
        raise WithholdingError("Nonresident alien withholding needs the Pub. 15-T adjustment "
                               "tables, which Aera does not apply yet.")
    if type(w4.step2_checked) is not bool:
        raise WithholdingError("Form W-4 Step 2 must be checked or not checked.")
    extra = _amount(w4.extra_withholding, "Additional withholding")
    if w4.form_year >= 2020:
        if w4.allowances is not None:
            raise WithholdingError("A 2020 or later Form W-4 has no withholding allowances.")
        return {"credit": _amount(w4.dependents_credit, "Step 3 credits"),
                "other_income": _amount(w4.other_income, "Step 4(a) other income"),
                "deductions": _amount(w4.deductions, "Step 4(b) deductions"), "extra": extra}
    if w4.filing_status == "head_of_household":
        raise WithholdingError("The Head of Household table cannot be used for a 2019 or earlier Form W-4.")
    if w4.step2_checked or any(_amount(value, "Form W-4 amount") != 0 for value in (
            w4.dependents_credit, w4.other_income, w4.deductions)):
        raise WithholdingError("A 2019 or earlier Form W-4 has no Step 2, Step 3 or Step 4(a)/(b).")
    if type(w4.allowances) is not int or w4.allowances < 0:
        raise WithholdingError("A 2019 or earlier Form W-4 needs a whole number of allowances.")
    return {"extra": extra}


def _bracket(table, adjusted):
    """The row in which the adjusted annual amount is at least column A."""
    rows = [tuple(Decimal(value) for value in row) for row in table]
    return max((row for row in rows if row[0] <= adjusted), key=lambda row: row[0])


def federal_income_tax_withholding(*, taxable_wages, pay_frequency, w4, pay_date,
                                   tables=PUB_15T_2026):
    """Return each Worksheet 1A line and the amount to withhold this pay period.

    taxable_wages is the employee's federal taxable wages for the period, after
    any pre-tax deductions that are excluded from income tax wages.
    """
    if type(pay_date) is not date:
        raise WithholdingError("Pay date is required.")
    if pay_date.year != tables["year"]:
        raise WithholdingError(f"No sourced withholding tables are loaded for wages paid in {pay_date.year}.")
    wages = _amount(taxable_wages, "Taxable wages")
    periods = tables["pay_periods"].get(pay_frequency)
    if periods is None:
        raise WithholdingError("Pay frequency must be one of " + ", ".join(tables["pay_periods"]) + ".")
    values = _checked_w4(w4)
    lines = {"1a": wages, "1b": Decimal(periods), "1c": wages * periods}
    if w4.form_year >= 2020:
        lines["1d"] = values["other_income"]
        lines["1e"] = lines["1c"] + lines["1d"]
        lines["1f"] = values["deductions"]
        lines["1g"] = Decimal("0") if w4.step2_checked else tables["step_1g"][
            "married_jointly" if w4.filing_status == "married_jointly" else "other"]
        lines["1h"] = lines["1f"] + lines["1g"]
        adjusted = max(lines["1e"] - lines["1h"], Decimal("0"))
        lines["1i"] = adjusted
        table_name = "step2_checkbox" if w4.step2_checked else "standard"
        credit = values["credit"]
    else:
        lines["1j"] = Decimal(w4.allowances)
        lines["1k"] = lines["1j"] * tables["allowance"]
        adjusted = max(lines["1c"] - lines["1k"], Decimal("0"))
        lines["1l"] = adjusted
        table_name = "standard"
        credit = Decimal("0")
    at_least, base, percent = _bracket(tables["tables"][table_name][w4.filing_status], adjusted)
    lines.update({"2a": adjusted, "2b": at_least, "2c": base, "2d": percent,
                  "2e": adjusted - at_least})
    lines["2f"] = (lines["2e"] * percent / 100).quantize(_CENT, rounding=ROUND_HALF_UP)
    lines["2g"] = base + lines["2f"]
    annual = lines["2g"]
    lines["2h"] = (annual / periods).quantize(_CENT, rounding=ROUND_HALF_UP)
    lines["3a"] = credit
    lines["3b"] = (credit / periods).quantize(_CENT, rounding=ROUND_HALF_UP)
    lines["3c"] = max(lines["2h"] - lines["3b"], Decimal("0"))
    lines["4a"] = values["extra"]
    lines["4b"] = lines["3c"] + lines["4a"]
    return MappingProxyType({
        "withholding": format(lines["4b"], ".2f"),
        "table": table_name, "filing_status": w4.filing_status,
        "lines": MappingProxyType({
            key: (str(int(value)) if key in {"1b", "1j", "2d"}
                  else format(value.quantize(_CENT), "f"))
            for key, value in lines.items()}),
        "source_id": tables["source_id"],
    })
