"""Prepaid/accrual release schedules. Pure exact-decimal logic; releases still post through the common boundary."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

CENT = Decimal("0.01")


class ScheduleError(ValueError):
    pass


@dataclass(frozen=True)
class Release:
    period: str  # YYYY-MM
    amount: Decimal


def _months(start, count):
    try:
        year, month = (int(part) for part in start.split("-"))
    except ValueError:
        raise ScheduleError(f"invalid start period {start!r}") from None
    if not 1 <= month <= 12:
        raise ScheduleError(f"invalid month in {start!r}")
    for _ in range(count):
        yield f"{year:04d}-{month:02d}"
        month += 1
        if month == 13:
            year, month = year + 1, 1


def prepaid_schedule(amount, start, months):
    if isinstance(amount, bool) or not isinstance(amount, (str, Decimal)):
        raise ScheduleError("amount must be a decimal string or Decimal")
    total = Decimal(amount)
    if not total.is_finite() or total <= 0:
        raise ScheduleError("amount must be positive and finite")
    if not isinstance(months, int) or isinstance(months, bool) or months <= 0:
        raise ScheduleError("months must be a positive integer")
    level = (total / months).quantize(CENT, rounding=ROUND_HALF_UP)
    periods = list(_months(start, months))
    rows, released = [], Decimal("0")
    for index, period in enumerate(periods):
        value = total - released if index == months - 1 else level
        rows.append(Release(period, value))
        released += value
    return rows


def accrual_schedule(amount, start, months):
    """Accrued expense release schedule: the same exact-decimal release rule as a prepaid schedule,
    with the final period taking the rounding remainder. No rate or rule is invented."""
    return prepaid_schedule(amount, start, months)


def accrual_tie_out(amount, rows, released_periods):
    """Opening balance, additions, released amount and closing balance for one accrual.
    Opening is zero for a new accrual; additions equal the total amount. Each period counts once."""
    if isinstance(amount, bool) or not isinstance(amount, (str, Decimal)):
        raise ScheduleError("amount must be a decimal string or Decimal")
    total = Decimal(amount)
    if not total.is_finite() or total <= 0:
        raise ScheduleError("amount must be positive and finite")
    known = {row.period for row in rows}
    released = set(released_periods)
    unknown = released - known
    if unknown:
        raise ScheduleError(f"released periods are outside the schedule: {', '.join(sorted(unknown))}")
    released_amount = sum((row.amount for row in rows if row.period in released), Decimal("0"))
    return {"opening": Decimal("0.00"), "additions": total, "released": released_amount,
            "closing": total - released_amount}


def release_for_period(rows, period, already_released):
    """Return (amount, updated released set). A period can be released only once."""
    if period in already_released:
        raise ScheduleError(f"period {period} already released")
    match = next((r for r in rows if r.period == period), None)
    if match is None:
        raise ScheduleError(f"period {period} is outside the schedule")
    return match.amount, frozenset(already_released) | {period}
