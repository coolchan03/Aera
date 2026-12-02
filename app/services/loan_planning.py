"""Nonposting loan forecasts. Money is rounded once per lender installment.

The reviewed loan-payment service remains the only path to a posted allocation.
A schedule is an estimate, not a lender statement or a second loan ledger.
"""
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP, localcontext

CENT = Decimal('0.01')
ZERO = Decimal('0.00')
FREQUENCIES = {'weekly': 52, 'biweekly': 26, 'monthly': 12, 'quarterly': 4, 'annual': 1}
COMPOUNDING = {'daily': 365, **FREQUENCIES}
ASSUMPTIONS = {
    'simple': 'Actual elapsed calendar days / 365, with interest rounded to cents each payment.',
    'compound': 'Nominal APR compounded at the chosen frequency; equal periodic equivalent rate. Calendar due dates do not change compound-period interest.',
}


def money(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def amount(value):
    return format(money(value), '.2f')


def due_date(start: date, frequency: str, period: int) -> date:
    if frequency in ('weekly', 'biweekly'):
        return start + timedelta(days=period * (7 if frequency == 'weekly' else 14))
    months = period * (12 // FREQUENCIES[frequency])
    year, month = divmod(start.year * 12 + start.month - 1 + months, 12)
    month += 1
    last = monthrange(year, month)[1]
    # An end-of-month commencement remains on end-of-month dates. Other
    # dates use the original day, not the previously clipped date.
    day = last if start.day == monthrange(start.year, start.month)[1] else min(start.day, last)
    return date(year, month, day)


def period_rate(apr, method, frequency, compounding, days):
    annual = apr / 100
    if method == 'simple':
        return annual * Decimal(days) / 365
    n = Decimal(COMPOUNDING[compounding])
    p = Decimal(FREQUENCIES[frequency])
    if not annual:
        return ZERO
    # Decimal exponentiation avoids introducing binary floats into money.
    return (1 + annual / n) ** (n / p) - 1


def plan(terms):
    """Return a dated, capped, nonposting schedule for validated terms.

    Additional principal and a payoff balloon are separate from regular debt
    service. Fees and escrow are cash outflows, never principal or interest.
    A payment below earned interest is refused (no hidden capitalization).
    """
    with localcontext() as ctx:
        ctx.prec = 42
        start = terms.balance_date
        balance = terms.beginning_balance
        try:
            dates = [due_date(start, terms.payment_frequency, p) for p in range(1, terms.installments + 1)]
        except (ValueError, OverflowError) as exc:
            raise ValueError('Schedule exceeds the supported calendar.') from exc
        rate_by_period = {r.period: r.apr_percent for r in terms.rate_changes}
        extras = {r.period: r.amount for r in terms.additional_principal}
        regular = terms.regular_payment
        # The optional computed payment is restricted to constant-rate equal
        # periods. Never guess the payment for an odd/day-count or variable loan.
        if regular is None:
            if terms.method != 'compound' or rate_by_period:
                raise ValueError('Enter the regular debt-service payment for simple or variable-rate loans.')
            r = period_rate(terms.apr_percent, terms.method, terms.payment_frequency, terms.compounding_frequency, 0)
            regular = money(balance * r / (1 - (1 + r) ** -terms.installments)) if r else money(balance / terms.installments)
            if not regular:
                regular = CENT
        rows = []
        totals = dict.fromkeys(('principal', 'interest', 'fee', 'escrow', 'cash_outflow'), ZERO)
        previous, apr = start, terms.apr_percent
        # Date one year after beginning date, using the same calendar rule.
        # For 29 February, next year's last February day is used.
        try:
            horizon = date(start.year+1, start.month, min(start.day, monthrange(start.year+1,start.month)[1]))
        except (ValueError, OverflowError) as exc:
            raise ValueError('Current-liability horizon exceeds the supported calendar.') from exc
        current_principal = ZERO
        for i, due in enumerate(dates, 1):
            if not balance:
                break
            apr = rate_by_period.get(i, apr)
            days = (due - previous).days
            interest = money(balance * period_rate(apr, terms.method, terms.payment_frequency, terms.compounding_frequency, days))
            if regular < interest:
                raise ValueError(f'Installment {i}: regular payment is below interest; negative amortization requires lender-specific review.')
            scheduled = min(balance, regular - interest)
            extra = min(balance - scheduled, extras.get(i, ZERO))
            remaining = balance - scheduled - extra
            balloon = remaining if i == terms.installments and terms.payoff_at_maturity else ZERO
            principal = scheduled + extra + balloon
            closing = balance - principal
            fee, escrow = terms.fee_per_payment, terms.escrow_per_payment
            outflow = principal + interest + fee + escrow
            for k,v in [('principal',principal),('interest',interest),('fee',fee),('escrow',escrow),('cash_outflow',outflow)]:
                totals[k] += v
            if due <= horizon:
                current_principal += principal
            rows.append({'period': i, 'due_date': due.isoformat(), 'days': days,
                         'apr_percent': format(apr, 'f'), 'opening_balance': amount(balance),
                         'scheduled_principal': amount(scheduled), 'additional_principal': amount(extra),
                         'balloon_principal': amount(balloon), 'principal': amount(principal),
                         'interest': amount(interest), 'fee': amount(fee), 'escrow': amount(escrow),
                         'cash_outflow': amount(outflow), 'closing_balance': amount(closing)})
            balance, previous = closing, due
        # The residual is deliberately unclassified. Classification of an
        # incomplete forecast is not a full current/noncurrent determination.
        classified = totals['principal'] - current_principal
        warnings = []
        if balance:
            warnings.append('A balance remains after the final modeled installment; verify the remaining term or balloon with the lender.')
        if len(rows) < terms.installments and (any(p > len(rows) for p in rate_by_period) or any(p > len(rows) for p in extras)):
            warnings.append('The loan pays off early; later rate changes or extra principal amounts were not applied.')
        warnings.append('Forecast allocations must be verified against lender evidence before recording a payment.')
        return {'format':'aera.loan-plan.v1', 'ledger_posted':False, 'forecast_only':True,
                'assumption':ASSUMPTIONS[terms.method], 'regular_payment':amount(regular),
                'payment_computed':terms.regular_payment is None, 'balance_date':start.isoformat(),
                'beginning_balance':amount(terms.beginning_balance), 'ending_balance':amount(balance),
                'current_principal_through':horizon.isoformat(), 'current_principal_forecast':amount(current_principal),
                'later_scheduled_principal':amount(classified), 'unclassified_residual':amount(balance),
                'totals':{k:amount(v) for k,v in totals.items()}, 'rows':rows,
                'warnings':warnings}
