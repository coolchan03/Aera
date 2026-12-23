"""State income tax withholding for pay dates in 2026, only for states implemented from the state's
own publication. Every other state with a wage income tax is refused; nothing is assumed.

IL: Illinois Department of Revenue, Booklet IL-700-T "Illinois Withholding Tax Tables", effective
January 1, 2026 (R-12/25), automated payroll method and example, read 2026-12-22.
https://tax.illinois.gov/content/dam/soi/en/web/tax/forms/withholding/documents/2026/il-700-t.pdf

KY: Department of Revenue, 42A003 (TCF)(10-2025) "2026 Kentucky Withholding Tax Formula": 3.5% after the
$3,360 standard deduction. https://revenue.ky.gov/Forms/2026%20Withholding%20Formula.pdf
PA: 3.07% of compensation; Commonwealth payroll memo 26-01 confirms the rate for 2026 (REV-415).
AZ: Form A-4 (2026): the elected percentage (0.5 to 3.5, or zero) of gross taxable wages; 2.0% when no form
is given. https://azdor.gov/sites/default/files/document/FORMS_WITHHOLDING_2026_A-4_f.pdf
MI: Form 446 (Rev. 02-26): 4.25% after the personal and dependency exemption allowance of $5,900 each;
zero exemptions without a certificate.
https://www.michigan.gov/taxes/-/media/Project/Websites/taxes/Forms/SUW/TY2026/446_Withholding-Guide_2026.pdf

LA: R-1306 (1/26): 3.09% after the standard deduction chosen in block A of Form L-4 (0 none, 1 $12,875,
2 $25,750). https://dam.ldr.la.gov/taxforms/1306-1-26.pdf
GA: 2026 Employer's Withholding Tax Guide, percentage method: 4.99% after the standard deduction and
$5,000 per dependent. Only pay dates from May 11, 2026; earlier dates used 5.19% and are refused.
https://dor.georgia.gov/document/document/2026-employers-tax-guide-updated-september-2026/download
UT: Publication 14 (revised April 2026), schedules effective June 1, 2026, whole dollars. Earlier pay
dates are refused. https://files.tax.utah.gov/tax/forms/pubs/pub-14.pdf

Local taxes (Kentucky occupational, Pennsylvania earned income, Michigan city) and employee-paid
unemployment contributions are not figured.
"""
from datetime import date
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal, InvalidOperation

YEAR = 2026
SUPPORTED = ("AL", "AZ", "CO", "GA", "IL", "KY", "LA", "MI", "MO", "PA", "UT")
# AL: Revenue Department withholding booklet (01/2026), pages 6-7.
# (maximum, minimum, step, per GI step, income where the reduction starts)
_AL_DEDUCTION = {"0": (3000, 2500, 500, 25, 25999), "S": (3000, 2500, 500, 25, 25999),
                 "MS": (4250, 2500, 250, 88, 12999), "M": (8500, 5000, 500, 175, 25999),
                 "H": (5200, 2500, 500, 135, 25999)}
_AL_PERSONAL = {"0": 0, "S": 1500, "MS": 1500, "M": 3000, "H": 3000}
# CO: DR 1098 withholding calculator, November 2025 revision for 2026.
_CO_RATE = Decimal("0.044")
# MO: 2026 Withholding Tax Formula.
_MO_DEDUCTION = {"single": 16100, "spouse_works": 16100, "mfs": 16100, "spouse_not_working": 32200, "hoh": 24150}
_MO_WIDTH = Decimal("1348")
_MO_RATES = tuple(Decimal(r) for r in ("0", "0.02", "0.025", "0.03", "0.035", "0.04", "0.045"))
_MO_TOP = Decimal("0.047")
_LA_RATE, _LA_DEDUCTIONS = Decimal("0.0309"), (Decimal("0"), Decimal("12875"), Decimal("25750"))
_GA_RATE, _GA_FROM, _GA_DEPENDENT = Decimal("0.0499"), date(2026, 5, 11), Decimal("5000")
_UT_RATE, _UT_PHASEOUT, _UT_FROM = Decimal("0.0445"), Decimal("0.013"), date(2026, 6, 1)
# pay periods a year -> (single base, single threshold, married base, married threshold)
_UT = {52: (9, 180, 19, 360), 26: (19, 360, 37, 719), 24: (20, 390, 40, 779), 12: (40, 779, 81, 1558),
       4: (121, 2337, 243, 4674), 2: (243, 4674, 485, 9348), 1: (485, 9348, 970, 18696)}
_AZ_PERCENTS = tuple(Decimal(p) for p in ("0", "0.5", "1.0", "1.5", "2.0", "2.5", "3.0", "3.5"))
_KY_RATE, _KY_DEDUCTION = Decimal("0.035"), Decimal("3360")
_PA_RATE = Decimal("0.0307")
_MI_RATE, _MI_EXEMPTION = Decimal("0.0425"), Decimal("5900")
_IL_RATE, _IL_LINE1, _IL_LINE2 = Decimal("0.0495"), Decimal("2925"), Decimal("1000")


class StateWithholdingError(ValueError):
    pass


def _whole(answers, key):
    value = answers.get(key, 0)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise StateWithholdingError(f"{key} must be a whole number of allowances, zero or more")
    return value


def _number(answers, key, default):
    try:
        value = Decimal(str(answers.get(key, "") or default))
    except InvalidOperation:
        raise StateWithholdingError(f"{key} is not a number") from None
    if not value.is_finite() or value < 0:
        raise StateWithholdingError(f"{key} cannot be negative")
    return value


def withholding(state, wages, pay_periods, answers, filing_status="single", pay_date=None, federal=None):
    """Tax for one payment. answers is the employee's state certificate, as a dictionary:
    IL {"line1", "line2"} allowances; AZ {"percent"}; MI {"exemptions"}; any state may add
    {"additional": extra amount}. LA {"block_a": 0, 1 or 2}; GA {"dependents"}. IL and LA require one;
    GA and UT also use the filing status and need the pay date.
    AL {"exemption": "0", "S", "MS", "M" or "H", "dependents"} is required, and federal is the federal
    income tax withheld from the same payment. CO {"allowance"} (DR 0004 line 2) is optional.
    MO {"status"} is needed when married."""
    if state not in SUPPORTED:
        raise StateWithholdingError(f"state income tax withholding for {state} is not implemented")
    if state == "IL" and answers is None:
        raise StateWithholdingError("the IL withholding certificate answers are required")
    if state == "LA" and (answers or {}).get("block_a") is None:
        raise StateWithholdingError("the block A entry of the LA Form L-4 (0, 1 or 2) is required")
    answers = answers or {}
    if pay_periods <= 0:
        raise StateWithholdingError("pay periods must be more than zero")
    extra, wages, periods = _number(answers, "additional", "0"), Decimal(wages), Decimal(pay_periods)
    cent = Decimal("0.01")

    def taxable(exempt):
        return max(Decimal("0"), wages - exempt.quantize(cent, ROUND_HALF_UP))

    if state in ("GA", "UT"):
        start = _GA_FROM if state == "GA" else _UT_FROM
        if pay_date is None or pay_date < start:
            raise StateWithholdingError(f"{state} is only figured for pay dates from {start.isoformat()}; "
                                        "the earlier 2026 rules are not included")
    if state == "AL":
        claim = str(answers.get("exemption", "")).strip().upper()
        if claim not in _AL_PERSONAL:
            raise StateWithholdingError("the Alabama Form A-4 exemption (0, S, MS, M or H) is required")
        if federal is None:
            raise StateWithholdingError("Alabama needs the federal income tax withheld")
        income = wages * periods
        top, floor, step, cut, start = _AL_DEDUCTION[claim]
        steps = max(Decimal("0"), income - start) / step
        deduction = max(Decimal(floor), top - cut * steps.to_integral_value(ROUND_CEILING))
        per_dependent = 1000 if income <= 50000 else 500 if income <= 100000 else 300
        net = max(Decimal("0"), income - deduction - Decimal(federal) * periods - _AL_PERSONAL[claim]
                  - _whole(answers, "dependents") * per_dependent)
        first, second = (Decimal("1000"), Decimal("5000")) if claim == "M" else (Decimal("500"), Decimal("2500"))
        annual = (min(net, first) * Decimal("0.02") + min(max(net - first, 0), second) * Decimal("0.04")
                  + max(net - first - second, 0) * Decimal("0.05"))
        tax = annual / periods
    elif state == "CO":
        allowance = _number(answers, "allowance", "11000" if filing_status == "mfj" else "5500")
        tax = max(Decimal("0"), wages * periods - allowance) * _CO_RATE / periods
    elif state == "MO":
        status = str(answers.get("status", "")).strip().lower()
        if not status:
            if filing_status == "mfj":
                raise StateWithholdingError("the MO W-4 status (spouse_works or spouse_not_working) is required")
            status = "hoh" if filing_status == "hoh" else "single"
        if status not in _MO_DEDUCTION:
            raise StateWithholdingError("the MO status must be one of " + ", ".join(_MO_DEDUCTION))
        rest = max(Decimal("0"), wages * periods - _MO_DEDUCTION[status])
        annual = Decimal("0")
        for rate in _MO_RATES:
            annual += min(rest, _MO_WIDTH) * rate
            rest = max(Decimal("0"), rest - _MO_WIDTH)
        tax = ((annual + rest * _MO_TOP) / periods).quantize(Decimal("1"), ROUND_HALF_UP)
    elif state == "LA":
        block = _whole(answers, "block_a")
        if block > 2:
            raise StateWithholdingError("block A must be 0, 1 or 2")
        tax = taxable(_LA_DEDUCTIONS[block] / periods) * _LA_RATE
    elif state == "GA":
        deduction = Decimal("30000") if filing_status == "mfj" else Decimal("15000")
        base = taxable(deduction / periods)
        dependents = (_whole(answers, "dependents") * _GA_DEPENDENT / periods).quantize(cent, ROUND_HALF_UP)
        tax = max(Decimal("0"), base - dependents) * _GA_RATE
    elif state == "UT":
        if pay_periods not in _UT:
            raise StateWithholdingError("Utah has no schedule here for that pay frequency")
        single_base, single_over, married_base, married_over = _UT[pay_periods]
        allowance, over = ((married_base, married_over) if filing_status == "mfj"
                           else (single_base, single_over))

        def dollars(value):
            return value.quantize(Decimal("1"), ROUND_HALF_UP)

        reduced = max(Decimal("0"), allowance - dollars(max(Decimal("0"), wages - over) * _UT_PHASEOUT))
        tax = max(Decimal("0"), dollars(wages * _UT_RATE) - reduced)
    elif state == "IL":
        exempt = _whole(answers, "line1") * _IL_LINE1 + _whole(answers, "line2") * _IL_LINE2
        tax = taxable(exempt / periods) * _IL_RATE
    elif state == "MI":
        tax = taxable(_whole(answers, "exemptions") * _MI_EXEMPTION / periods) * _MI_RATE
    elif state == "PA":
        tax = wages * _PA_RATE
    elif state == "KY":
        tax = max(Decimal("0"), wages * periods - _KY_DEDUCTION) * _KY_RATE / periods
    else:  # AZ
        percent = _number(answers, "percent", "2.0")
        if percent not in _AZ_PERCENTS:
            raise StateWithholdingError("the Arizona percentage must be 0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0 or 3.5")
        tax = wages * percent / 100
    return (tax + extra).quantize(cent, ROUND_HALF_UP)
