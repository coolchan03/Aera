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
SUPPORTED = ("AL", "AZ", "CO", "GA", "IL", "KS", "KY", "LA", "MI", "MO", "ND", "NE", "OK", "PA", "UT", "VA", "WI")


def _rows(text):
    """"over base rate, ..." as Decimal rows, for annual bracket tables."""
    return tuple(tuple(Decimal(v) for v in row.split()) for row in text.split(","))


# Annual tables: (over, tax on that amount, rate on the excess). (single or head of household, married)
# KS: KW-100 (Rev. 10-24), table 7. NE: 2026 Circular EN, table 7. OK: 2026 OW-2, table 7.
_TABLES = {
    "KS": (_rows("3605 0 .052, 26605 1196 .0558"), _rows("8240 0 .052, 54240 2392 .0558")),
    "NE": (_rows("3430 0 .0226, 6710 74.13 .0322, 21810 560.35 .0421, 31610 972.93 .0435, "
                 "40130 1343.55 .0448, 75370 2922.30 .046"),
           _rows("8190 0 .0226, 13010 108.93 .0322, 32400 733.29 .0421, 50400 1491.09 .0435, "
                 "62530 2018.75 .0448, 82920 2932.22 .046")),
    "OK": (_rows("10100 0 .025, 11250 28.75 .035, 13550 109.25 .045"),
           _rows("20200 0 .025, 22500 57.50 .035, 27100 218.50 .045")),
}
# ND: 2026 rates booklet, annual tables for Forms W-4 from 2020 on.
_ND = {"single": _rows("57625 0 .0195, 258450 3916.09 .025"), "mfj": _rows("57500 0 .0195, 168525 2164.99 .025"),
       "hoh": _rows("78475 0 .0195, 289675 4118.40 .025")}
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
    MO {"status"} is needed when married. KS {"personal": 0, 1 or 2, "dependents"} is required.
    NE and OK {"allowances"}; VA {"exemptions", "age_blind"}; WI {"exemptions"}."""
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
    def bracket(rows, amount):
        for over, base, rate in reversed(rows):
            if amount > over:
                return base + (amount - over) * rate
        return Decimal("0")

    def whole(value):
        return value.quantize(Decimal("1"), ROUND_HALF_UP)

    married = 1 if filing_status == "mfj" else 0
    if state == "KS":
        if answers.get("personal") is None:
            raise StateWithholdingError("the Kansas K-4 personal allowances (0, 1 or 2) are required")
        personal = _whole(answers, "personal")
        if personal > 2:
            raise StateWithholdingError("Kansas personal allowances must be 0, 1 or 2")
        head = 2320 if filing_status == "hoh" and personal else 0
        exempt = personal * 9160 + head + _whole(answers, "dependents") * 2320
        tax = whole(bracket(_TABLES["KS"][married], wages * periods - exempt) / periods)  # KW-100 allows this
    elif state == "OK":
        exempt = _whole(answers, "allowances") * 1000
        tax = whole(bracket(_TABLES["OK"][married], wages * periods - exempt) / periods)
    elif state == "NE":
        def nebraska(count):
            return bracket(_TABLES["NE"][married], wages * periods - count * 2440) / periods

        tax = nebraska(_whole(answers, "allowances"))
        if tax < wages * Decimal("0.015"):
            # special minimum: at least half of a single person with 1 allowance (married with 2)
            tax = max(tax, nebraska(2 if married else 1) / 2)
    elif state == "ND":
        tax = whole(bracket(_ND.get(filing_status, _ND["single"]), wages * periods) / periods)
    elif state == "VA":
        annual = max(Decimal("0"), wages * periods - 8500 - _whole(answers, "exemptions") * 930
                     - _whole(answers, "age_blind") * 800)
        rows = _rows("0 0 .02, 3000 60 .03, 5000 120 .05, 17000 720 .0575")
        tax = whole(bracket(rows, annual) / periods)
    elif state == "WI":
        gross = wages * periods
        low, high, full, rate = (25727, 73032, 9461, Decimal(".20")) if married else (17780, 73630, 6702, Decimal(".12"))
        deduction = Decimal("0") if gross >= high else full - max(Decimal("0"), gross - low) * rate
        net = max(Decimal("0"), gross - deduction - _whole(answers, "exemptions") * 400)
        rows = _rows("0 0 .0354, 12760 451.70 .0465, 25520 1045.04 .053, 280950 14582.83 .0765")
        tax = bracket(rows, net) / periods
    elif state == "AL":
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
