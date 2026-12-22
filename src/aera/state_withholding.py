"""State income tax withholding for pay dates in 2026, only for states implemented from the state's
own publication. Every other state with a wage income tax is refused; nothing is assumed.

IL: Illinois Department of Revenue, Booklet IL-700-T "Illinois Withholding Tax Tables", effective
January 1, 2026 (R-12/25), automated payroll method and example, read 2026-12-22.
https://tax.illinois.gov/content/dam/soi/en/web/tax/forms/withholding/documents/2026/il-700-t.pdf
"""
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

YEAR = 2026
SUPPORTED = ("IL",)
_IL_RATE, _IL_LINE1, _IL_LINE2 = Decimal("0.0495"), Decimal("2925"), Decimal("1000")


class StateWithholdingError(ValueError):
    pass


def _whole(answers, key):
    value = answers.get(key, 0)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise StateWithholdingError(f"{key} must be a whole number of allowances, zero or more")
    return value


def withholding(state, wages, pay_periods, answers):
    """Tax for one payment. answers is the employee's state certificate, for IL (Form IL-W-4):
    {"line1": allowances, "line2": additional allowances, "additional": extra amount}."""
    if state not in SUPPORTED:
        raise StateWithholdingError(f"state income tax withholding for {state} is not implemented")
    if answers is None:
        raise StateWithholdingError(f"the {state} withholding certificate answers are required")
    try:
        extra = Decimal(str(answers.get("additional", "0") or "0"))
    except InvalidOperation:
        raise StateWithholdingError("the additional amount is not a number") from None
    if not extra.is_finite() or extra < 0 or pay_periods <= 0:
        raise StateWithholdingError("the additional amount and pay periods cannot be negative")
    exempt = (_whole(answers, "line1") * _IL_LINE1 + _whole(answers, "line2") * _IL_LINE2) / Decimal(pay_periods)
    exempt = exempt.quantize(Decimal("0.01"), ROUND_HALF_UP)  # as the booklet's example does
    taxable = max(Decimal("0"), Decimal(wages) - exempt)
    return (taxable * _IL_RATE + extra).quantize(Decimal("0.01"), ROUND_HALF_UP)
