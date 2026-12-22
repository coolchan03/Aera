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

Local taxes (Kentucky occupational, Pennsylvania earned income, Michigan city) and employee-paid
unemployment contributions are not figured.
"""
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

YEAR = 2026
SUPPORTED = ("AZ", "IL", "KY", "MI", "PA")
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


def withholding(state, wages, pay_periods, answers):
    """Tax for one payment. answers is the employee's state certificate, as a dictionary:
    IL {"line1", "line2"} allowances; AZ {"percent"}; MI {"exemptions"}; any state may add
    {"additional": extra amount}. KY and PA need none; IL requires one."""
    if state not in SUPPORTED:
        raise StateWithholdingError(f"state income tax withholding for {state} is not implemented")
    if answers is None and state == "IL":
        raise StateWithholdingError("the IL withholding certificate answers are required")
    answers = answers or {}
    if pay_periods <= 0:
        raise StateWithholdingError("pay periods must be more than zero")
    extra, wages, periods = _number(answers, "additional", "0"), Decimal(wages), Decimal(pay_periods)
    cent = Decimal("0.01")

    def taxable(exempt):
        return max(Decimal("0"), wages - exempt.quantize(cent, ROUND_HALF_UP))

    if state == "IL":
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
