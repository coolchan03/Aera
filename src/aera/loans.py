"""Loan amortization. Pure exact-decimal math; no ledger mutation."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP, getcontext

getcontext().prec = 50
CENT = Decimal("0.01")


class LoanError(ValueError):
    pass


@dataclass(frozen=True)
class ScheduleRow:
    period: int
    payment: Decimal
    interest: Decimal
    principal: Decimal
    closing_balance: Decimal


def _exact(value, name):
    if isinstance(value, bool) or not isinstance(value, (str, Decimal)):
        raise LoanError(f"{name} must be a decimal string, not {type(value).__name__}")
    try:
        number = Decimal(value)
    except Exception as error:
        raise LoanError(f"{name} is not a decimal: {value!r}") from error
    if not number.is_finite():
        raise LoanError(f"{name} must be finite")
    return number


def amortization_schedule(principal, annual_rate, periods):
    """Level-payment schedule, monthly periods, payments rounded to cents.
    The final period absorbs rounding so principal retires exactly."""
    p = _exact(principal, "principal")
    r = _exact(annual_rate, "annual_rate") / 12
    if p <= 0:
        raise LoanError("principal must be positive")
    if not isinstance(periods, int) or isinstance(periods, bool) or periods <= 0:
        raise LoanError("periods must be a positive integer")
    if r == 0:
        level = (p / periods).quantize(CENT, rounding=ROUND_HALF_UP)
    else:
        factor = r * (1 + r) ** periods / ((1 + r) ** periods - 1)
        level = (p * factor).quantize(CENT, rounding=ROUND_HALF_UP)
    balance = p
    rows = []
    for period in range(1, periods + 1):
        interest = (balance * r).quantize(CENT, rounding=ROUND_HALF_UP)
        if period == periods:
            principal_part = balance
        else:
            principal_part = level - interest
        payment = interest + principal_part
        balance = balance - principal_part
        rows.append(ScheduleRow(period, payment, interest, principal_part, balance))
    return rows
