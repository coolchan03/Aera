"""Loan amortization. Pure exact-decimal math; no ledger mutation."""
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP, getcontext

from aera import security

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


def _per_year(value):
    if value not in (1, 2, 4, 6, 12, 24, 26, 52):
        raise LoanError("payments_per_year must be 1, 2, 4, 6, 12, 24, 26 or 52")
    return value


FREQUENCIES = ((12, "Monthly"), (24, "Twice a month"), (26, "Every two weeks"), (52, "Weekly"), (6, "Every two months"),
               (4, "Quarterly"), (2, "Twice a year"), (1, "Yearly"))


def _add_months(day, months):
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    return date(year, month + 1, min(day.day, monthrange(year, month + 1)[1]))


def due_date(first, payments_per_year, number):
    """ISO date of payment number. Month-based dates keep the first payment's day, or the month's last day.
    Twice a month: every second payment falls 15 days of the month after the first one's day."""
    try:
        start = date.fromisoformat(str(first))
    except ValueError:
        raise LoanError("first payment must be a date (YYYY-MM-DD)") from None
    step = number - 1
    if _per_year(payments_per_year) in (26, 52):
        return (start + timedelta(days=step * (364 // payments_per_year))).isoformat()
    if payments_per_year == 24:
        months, second = divmod(step, 2)
        day = _add_months(start, months)
        if second:
            if start.day <= 15:
                day = day.replace(day=min(start.day + 15, monthrange(day.year, day.month)[1]))
            else:
                day = _add_months(start.replace(day=start.day - 15), months + 1)
        return day.isoformat()
    return _add_months(start, step * (12 // payments_per_year)).isoformat()


def amortization_schedule(principal, annual_rate, periods, payments_per_year=12):
    """Level-payment schedule, monthly periods unless payments_per_year says otherwise, payments rounded to cents.
    The final period absorbs rounding so principal retires exactly."""
    p = _exact(principal, "principal")
    r = _exact(annual_rate, "annual_rate") / _per_year(payments_per_year)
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


@dataclass(frozen=True)
class ExtraScheduleRow:
    period: int
    payment: Decimal
    interest: Decimal
    principal: Decimal
    extra_principal: Decimal
    closing_balance: Decimal


def schedule_with_extra(principal, annual_rate, periods, extra):
    """Level-payment schedule with one-time extra principal by period number.
    Extra principal is capped at the remaining balance; the loan ends when the balance reaches zero."""
    p = _exact(principal, "principal")
    r = _exact(annual_rate, "annual_rate") / 12
    if p <= 0:
        raise LoanError("principal must be positive")
    if not isinstance(periods, int) or isinstance(periods, bool) or periods <= 0:
        raise LoanError("periods must be a positive integer")
    extras = {}
    for period, amount in extra.items():
        if not isinstance(period, int) or isinstance(period, bool) or not 1 <= period <= periods:
            raise LoanError(f"extra principal period {period!r} is outside 1..{periods}")
        value = _exact(amount, "extra principal")
        if value <= 0:
            raise LoanError("extra principal must be positive")
        extras[period] = value
    if r == 0:
        level = (p / periods).quantize(CENT, rounding=ROUND_HALF_UP)
    else:
        factor = r * (1 + r) ** periods / ((1 + r) ** periods - 1)
        level = (p * factor).quantize(CENT, rounding=ROUND_HALF_UP)
    balance, rows = p, []
    for period in range(1, periods + 1):
        interest = (balance * r).quantize(CENT, rounding=ROUND_HALF_UP)
        scheduled = balance if period == periods else min(level - interest, balance)
        balance -= scheduled
        added = min(extras.get(period, Decimal("0")), balance)
        balance -= added
        rows.append(ExtraScheduleRow(period, interest + scheduled, interest, scheduled, added, balance))
        if balance == 0:
            break
    return rows


@dataclass(frozen=True)
class Allocation:
    interest: Decimal
    fees: Decimal
    escrow: Decimal
    principal: Decimal
    shortfall: bool   # payment did not cover everything due ahead of principal
    suggested: bool   # True when produced by the default order; needs human approval


def allocate_payment(received, interest_due, fees_due, escrow_due, manual=None):
    """Suggest how a received payment splits: interest, fees, escrow, then principal.
    Everything not due ahead of principal goes to principal; nothing is silently expensed."""
    amount = _exact(received, "received")
    if amount <= 0:
        raise LoanError("received must be positive")
    dues = [(_exact(v, n)) for v, n in ((interest_due, "interest_due"), (fees_due, "fees_due"), (escrow_due, "escrow_due"))]
    if any(d < 0 for d in dues):
        raise LoanError("amounts due cannot be negative")
    if manual is not None:
        parts = {k: _exact(manual.get(k, "0"), k) for k in ("interest", "fees", "escrow", "principal")}
        if any(v < 0 for v in parts.values()) or sum(parts.values()) != amount:
            raise LoanError("manual allocation must be non-negative and add up to the payment")
        return Allocation(parts["interest"], parts["fees"], parts["escrow"], parts["principal"], False, False)
    remaining, paid = amount, []
    for due in dues:
        take = min(due, remaining)
        paid.append(take)
        remaining -= take
    shortfall = any(p < d for p, d in zip(paid, dues))
    return Allocation(paid[0], paid[1], paid[2], remaining, shortfall, True)


@dataclass(frozen=True)
class VariableRow:
    period: int
    rate: Decimal  # annual rate in force for this period
    payment: Decimal
    interest: Decimal
    principal: Decimal
    closing_balance: Decimal


def _level_payment(balance, monthly_rate, remaining):
    if monthly_rate == 0:
        return (balance / remaining).quantize(CENT, rounding=ROUND_HALF_UP)
    factor = monthly_rate * (1 + monthly_rate) ** remaining / ((1 + monthly_rate) ** remaining - 1)
    return (balance * factor).quantize(CENT, rounding=ROUND_HALF_UP)


def variable_rate_schedule(principal, initial_rate, periods, changes, payments_per_year=12):
    """Schedule where the annual rate changes at given period numbers (2..periods).
    The level payment is recomputed at each reset from the remaining balance and periods."""
    balance = _exact(principal, "principal")
    rate = _exact(initial_rate, "initial_rate")
    if balance <= 0:
        raise LoanError("principal must be positive")
    if not isinstance(periods, int) or isinstance(periods, bool) or periods <= 0:
        raise LoanError("periods must be a positive integer")
    per_year = _per_year(payments_per_year)
    resets = {}
    for period, new_rate in changes.items():
        if not isinstance(period, int) or isinstance(period, bool) or not 2 <= period <= periods:
            raise LoanError(f"rate change period {period!r} must be within 2..{periods}")
        value = _exact(new_rate, "rate")
        if value < 0:
            raise LoanError("rate cannot be negative")
        resets[period] = value
    rows, level = [], None
    for period in range(1, periods + 1):
        if period == 1 or period in resets:
            rate = resets.get(period, rate)
            level = _level_payment(balance, rate / per_year, periods - period + 1)
        interest = (balance * rate / per_year).quantize(CENT, rounding=ROUND_HALF_UP)
        principal_part = balance if period == periods else min(level - interest, balance)
        balance -= principal_part
        rows.append(VariableRow(period, rate, interest + principal_part, interest, principal_part, balance))
    return rows


@dataclass(frozen=True)
class CompoundResult:
    balance: Decimal
    interest: Decimal


@dataclass(frozen=True)
class ReconciliationResult:
    period: int
    differences: dict

    @property
    def matched(self):
        return not self.differences


def _finite_money(value, name):
    if not isinstance(value, Decimal) or not value.is_finite():
        raise LoanError(f"{name} must be a finite Decimal")
    if value < 0:
        raise LoanError(f"{name} must be non-negative")
    return value


def accrue_compound(principal, annual_rate, periods, payments_per_year=12):
    """Interest capitalised into the balance each period, no payments. Rounded to cents per period."""
    principal = _finite_money(principal, "principal")
    if principal <= 0:
        raise LoanError("principal must be positive")
    annual_rate = _finite_money(annual_rate, "annual_rate")
    if not isinstance(periods, int) or isinstance(periods, bool) or periods <= 0:
        raise LoanError("periods must be a positive integer")
    if not isinstance(payments_per_year, int) or isinstance(payments_per_year, bool) or payments_per_year <= 0:
        raise LoanError("payments_per_year must be a positive integer")
    rate = annual_rate / payments_per_year
    balance = principal
    total = Decimal("0")
    for _ in range(periods):
        interest = (balance * rate).quantize(CENT, rounding=ROUND_HALF_UP)
        balance += interest
        total += interest
    return CompoundResult(balance, total)


def reconcile_statement(rows, period, interest, principal):
    """Compare one lender-statement period with the schedule. Differences are statement minus schedule."""
    if not isinstance(period, int) or isinstance(period, bool) or not 1 <= period <= len(rows):
        raise LoanError(f"period {period} is not in the schedule")
    interest = _finite_money(interest, "statement interest")
    principal = _finite_money(principal, "statement principal")
    row = rows[period - 1]
    differences = {}
    if interest != row.interest:
        differences["interest"] = interest - row.interest
    if principal != row.principal:
        differences["principal"] = principal - row.principal
    return ReconciliationResult(period, differences)


def simple_interest_for_days(principal, annual_rate, days, day_basis):
    """Interest = principal * annual_rate * days / day_basis, half-up to cents.
    The day basis (for example 360 or 365) is supplied by the caller; no convention is assumed."""
    principal = _finite_money(principal, "principal")
    annual_rate = _finite_money(annual_rate, "annual_rate")
    if not isinstance(days, int) or isinstance(days, bool) or days < 0:
        raise LoanError("days must be a non-negative integer")
    if not isinstance(day_basis, int) or isinstance(day_basis, bool) or day_basis <= 0:
        raise LoanError("day_basis must be a positive integer supplied by the caller")
    return (principal * annual_rate * days / day_basis).quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class AssumptionEntry:
    effective_on: object
    annual_rate: Decimal
    source: str


@dataclass(frozen=True)
class AssumptionHistory:
    """Immutable, append-only record of rate assumptions. record() returns a new history."""
    entries: tuple = ()

    def record(self, effective_on, annual_rate, source):
        import datetime
        if not isinstance(effective_on, datetime.date):
            raise LoanError("effective_on must be a date")
        annual_rate = _finite_money(annual_rate, "annual_rate")
        if not source or not source.strip():
            raise LoanError("a source reference is required for each assumption")
        if self.entries and effective_on <= self.entries[-1].effective_on:
            raise LoanError("assumption dates must be strictly increasing; history is never rewritten")
        return AssumptionHistory(self.entries + (AssumptionEntry(effective_on, annual_rate, source),))

    def rate_on(self, on):
        applicable = [e for e in self.entries if e.effective_on <= on]
        if not applicable:
            raise LoanError(f"no assumption in effect on {on.isoformat()}")
        return applicable[-1].annual_rate


DAY_BASES = (0, 360, 365)


@dataclass(frozen=True)
class LoanRecord:
    """A saved loan's inputs. The schedule is computed from these when needed.

    rate_changes are (payment number, new annual rate, source) for a variable rate: from
    that payment on, the new rate applies and the level payment is worked out again
    from the balance and the payments left. day_basis 0 charges each payment period
    the annual rate divided by the payments per year; 360 or 365 charges the actual
    days since the previous due date (or since start_date for the first payment)
    divided by that basis, as the note says. Rates and the day basis come from the
    loan documents; none is assumed.
    """
    loan_id: str
    name: str
    principal: Decimal
    annual_rate: Decimal
    periods: int
    payments_per_year: int = 12
    first_payment: str = ""  # ISO date of payment 1; empty when not known
    rate_changes: tuple = ()
    day_basis: int = 0
    start_date: str = ""  # ISO date interest starts; needed for a day basis

    def __post_init__(self):
        if not self.loan_id or not self.name:
            raise LoanError("loan_id and name are required")
        _exact(self.principal, "principal")
        _exact(self.annual_rate, "annual_rate")
        if not isinstance(self.periods, int) or isinstance(self.periods, bool) or self.periods <= 0:
            raise LoanError("periods must be a positive integer")
        _per_year(self.payments_per_year)
        if self.first_payment:
            due_date(self.first_payment, self.payments_per_year, 1)
        seen = set()
        for change in self.rate_changes:
            if not isinstance(change, tuple) or len(change) != 3:
                raise LoanError("each rate change is (payment number, annual rate, source)")
            number, rate, source = change
            if not isinstance(number, int) or isinstance(number, bool) or not 2 <= number <= self.periods:
                raise LoanError(f"a rate change starts at a payment from 2 to {self.periods}")
            if number in seen:
                raise LoanError("only one rate change can start at each payment")
            seen.add(number)
            if _exact(rate, "rate") < 0:
                raise LoanError("rate cannot be negative")
            if not isinstance(source, str) or not source.strip():
                raise LoanError("each rate change needs its source, such as the lender's notice")
        if self.day_basis not in DAY_BASES:
            raise LoanError("day basis must be 0 (per payment period), 360 or 365")
        if self.day_basis:
            if not self.first_payment or not self.start_date:
                raise LoanError("interest by days needs the loan's start date and first payment date")
            try:
                start = date.fromisoformat(self.start_date)
            except ValueError:
                raise LoanError("start date must be a date (YYYY-MM-DD)") from None
            if start >= date.fromisoformat(self.first_payment):
                raise LoanError("the start date must come before the first payment")

    def rate_for(self, number):
        rate = self.annual_rate
        for start, new_rate, _source in sorted(self.rate_changes):
            if start <= number:
                rate = new_rate
        return rate

    def schedule(self):
        if self.day_basis:
            return self._day_count_schedule()
        if self.rate_changes:
            return [ScheduleRow(r.period, r.payment, r.interest, r.principal, r.closing_balance)
                    for r in variable_rate_schedule(self.principal, self.annual_rate, self.periods,
                                                    {n: rate for n, rate, _s in self.rate_changes},
                                                    self.payments_per_year)]
        return amortization_schedule(self.principal, self.annual_rate, self.periods, self.payments_per_year)

    def _day_count_schedule(self):
        """Level payment from the periodic formula; interest by actual days between due dates.
        The level payment is worked out again at each rate change; the last payment clears the balance."""
        balance, rows, level = Decimal(self.principal), [], None
        previous = date.fromisoformat(self.start_date)
        for number in range(1, self.periods + 1):
            rate = self.rate_for(number)
            if level is None or any(n == number for n, _r, _s in self.rate_changes):
                level = _level_payment(balance, rate / self.payments_per_year, self.periods - number + 1)
            due = date.fromisoformat(self.due(number))
            interest = (balance * rate * (due - previous).days / self.day_basis).quantize(CENT, rounding=ROUND_HALF_UP)
            principal_part = balance if number == self.periods else min(max(level - interest, Decimal("0")), balance)
            balance -= principal_part
            rows.append(ScheduleRow(number, interest + principal_part, interest, principal_part, balance))
            previous = due
        return rows

    def due(self, number):
        """Date of payment number, or "" when the first payment date is not known."""
        return due_date(self.first_payment, self.payments_per_year, number) if self.first_payment else ""

    def to_dict(self):
        data = {"loan_id": self.loan_id, "name": self.name, "principal": str(self.principal),
                "annual_rate": str(self.annual_rate), "periods": self.periods,
                "payments_per_year": self.payments_per_year, "first_payment": self.first_payment}
        if self.rate_changes:
            data["rate_changes"] = [[n, str(rate), source] for n, rate, source in self.rate_changes]
        if self.day_basis:
            data["day_basis"], data["start_date"] = self.day_basis, self.start_date
        return data

    @classmethod
    def from_dict(cls, data):
        return cls(data["loan_id"], data["name"], Decimal(data["principal"]),
                   Decimal(data["annual_rate"]), int(data["periods"]),
                   int(data.get("payments_per_year", 12)), data.get("first_payment", ""),
                   tuple((int(n), Decimal(rate), source) for n, rate, source in data.get("rate_changes", [])),
                   int(data.get("day_basis", 0)), data.get("start_date", ""))


def payoff_quote(loan, payments_made, on, *, day_basis=0, fees=Decimal("0")):
    """(principal, interest, total, per diem, interest from) to pay a loan off on a date: the schedule balance
    after the payments made, plus simple daily interest since the last of those due dates. The day basis and
    fees come from the lender; none is assumed."""
    rows = loan.schedule()
    if not isinstance(payments_made, int) or not 0 <= payments_made < len(rows):
        raise LoanError(f"payments made must be from 0 to {len(rows) - 1}")
    basis = day_basis or loan.day_basis
    if basis not in (360, 365):
        raise LoanError("enter the day basis in the loan documents, 360 or 365")
    since = loan.due(payments_made) if payments_made else loan.start_date
    if not since:
        raise LoanError("the loan needs its first payment date, and its start date before the first payment")
    days = (date.fromisoformat(on) - date.fromisoformat(since)).days
    if days < 0:
        raise LoanError(f"the payoff date cannot be before {since}")
    principal = rows[payments_made - 1].closing_balance if payments_made else Decimal(loan.principal).quantize(CENT)
    rate = loan.rate_for(payments_made + 1)
    interest = simple_interest_for_days(principal, rate, days, basis)
    per_diem = simple_interest_for_days(principal, rate, 1, basis)
    fees = _finite_money(fees, "fees")
    return principal, interest, principal + interest + fees, per_diem, since


def list_loans(store):
    from aera.company_records import load_state
    rows = load_state(store).get("loans") or []
    return [LoanRecord.from_dict(r) if isinstance(r, dict) else r for r in rows]


def save_loan(store, loan):
    security.permit(store.path, "records")
    from aera.company_records import update_group

    def mutate(current):
        current = [r.to_dict() if isinstance(r, LoanRecord) else r for r in (current if isinstance(current, list) else [])]
        record = loan.to_dict()
        index = next((i for i, r in enumerate(current) if r.get("loan_id") == loan.loan_id), None)
        if index is None:
            current.append(record)
        else:
            current[index] = record
        return current, loan

    return update_group(store, "loans", list, mutate)


def delete_loan(store, loan_id):
    security.permit(store.path, "records")
    from aera.company_records import update_group

    def mutate(current):
        current = [r for r in (current if isinstance(current, list) else []) if r.get("loan_id") != loan_id]
        return current, None

    return update_group(store, "loans", list, mutate)
