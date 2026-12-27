"""Federal payroll deposit due dates for 2026 pay runs (IRS Publication 15, section 11).

Aera does not know the lookback-period total that sets an employer's schedule, so both the monthly and the
semiweekly date are given. $100,000 or more accumulated inside one deposit period is due the next business
day and makes the employer a semiweekly depositor for the rest of the year and the next. The $2,500 small
balance and Form 944 exceptions are not applied. Liability dates are pay dates.
"""
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

D = Decimal
# Legal holidays in the District of Columbia, which move IRS due dates.
HOLIDAYS = frozenset(date.fromisoformat(day) for day in (
    "2026-01-01", "2026-01-19", "2026-02-16", "2026-04-16", "2026-05-25", "2026-06-19", "2026-07-03",
    "2026-09-07", "2026-10-12", "2026-11-11", "2026-11-26", "2026-12-25",
    "2027-01-01", "2027-01-18", "2027-02-15", "2027-04-16"))
NEXT_DAY = D("100000")
FUTA_THRESHOLD = D("500")


def is_business_day(day):
    return day.weekday() < 5 and day not in HOLIDAYS


def next_business_day(day):
    while not is_business_day(day):
        day += timedelta(days=1)
    return day


def monthly_due(paid_on):
    year, month = (paid_on.year + 1, 1) if paid_on.month == 12 else (paid_on.year, paid_on.month + 1)
    return next_business_day(date(year, month, 15))


def semiweekly_period_end(paid_on):
    """Wednesday to Friday paydays end Friday; Saturday to Tuesday paydays end Tuesday."""
    weekday = paid_on.weekday()
    target = 4 if weekday in (2, 3, 4) else 1
    return paid_on + timedelta(days=(target - weekday) % 7)


def semiweekly_due(paid_on):
    """The following Wednesday or Friday, with at least three business days after the period ends."""
    end = semiweekly_period_end(paid_on)
    due = end + timedelta(days=5 if end.weekday() == 4 else 3)
    weekdays = [end + timedelta(days=n) for n in range(1, (due - end).days + 1)]
    extra = sum(1 for day in weekdays if day.weekday() < 5 and day in HOLIDAYS)
    for _ in range(extra):
        due = next_business_day(due + timedelta(days=1))
    return next_business_day(due)


def _form941_amount(result):
    return (result.income_tax + result.ss_employee + result.ss_employer + result.medicare_employee
            + result.medicare_employer + result.additional_medicare)


def form941_deposits(runs):
    """(pay date, liability, monthly due, semiweekly due, next-day due or None) per approved pay date."""
    by_day = defaultdict(lambda: D("0"))
    for run in runs:
        if run.status == "approved":
            by_day[run.pay_date] += sum((_form941_amount(r) for r in run.results), D("0"))
    rows, accumulated = [], defaultdict(lambda: D("0"))
    for day in sorted(by_day):
        period = (semiweekly_period_end(day), (day.month - 1) // 3)  # a quarter change splits a period
        accumulated[period] += by_day[day]
        urgent = None
        if accumulated[period] >= NEXT_DAY:
            urgent = next_business_day(day + timedelta(days=1))
            accumulated[period] = D("0")
        rows.append((day, by_day[day], monthly_due(day), semiweekly_due(day), urgent))
    return tuple(rows)


def futa_deposits(runs, year=2026):
    """((quarter, amount to deposit, due date, amount carried), ...). Over $500 is due at the end of the
    month after the quarter; $500 or less carries forward, and the fourth quarter is due January 31.
    State credit reductions are added on Form 940 and are not included here."""
    totals = defaultdict(lambda: D("0"))
    for run in runs:
        if run.status == "approved" and run.pay_date.year == year:
            totals[(run.pay_date.month + 2) // 3] += sum((r.futa_employer for r in run.results), D("0"))
    rows, carried = [], D("0")
    dues = {1: date(year, 4, 30), 2: date(year, 7, 31), 3: date(year, 10, 31), 4: date(year + 1, 1, 31)}
    for quarter in range(1, 5):
        carried += totals.get(quarter, D("0"))
        if carried and (carried > FUTA_THRESHOLD or quarter == 4):
            rows.append((quarter, carried, next_business_day(dues[quarter]), D("0")))
            carried = D("0")
        elif totals.get(quarter):
            rows.append((quarter, D("0"), None, carried))
    return tuple(rows)
