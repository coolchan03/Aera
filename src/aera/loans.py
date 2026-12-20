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
    fees: Decimal = Decimal("0.00")
    escrow: Decimal = Decimal("0.00")

    @property
    def total_payment(self):
        """Cash paid in this period: principal and interest plus any fee and escrow amounts."""
        return self.payment + self.fees + self.escrow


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


def _period_charge(value, name):
    amount = _exact(value, name)
    if amount < 0:
        raise LoanError(f"{name} cannot be negative")
    rounded = amount.quantize(CENT, rounding=ROUND_HALF_UP)
    if rounded != amount:
        raise LoanError(f"{name} must be an exact number of cents")
    return rounded


def amortization_schedule(principal, annual_rate, periods, *, fees="0.00", escrow="0.00"):
    """Level-payment schedule, monthly periods, payments rounded to cents.
    The final period absorbs rounding so principal retires exactly. Optional constant per-period
    fees and escrow are carried on each row as separate amounts; they never reduce principal."""
    p = _exact(principal, "principal")
    r = _exact(annual_rate, "annual_rate") / 12
    if p <= 0:
        raise LoanError("principal must be positive")
    if not isinstance(periods, int) or isinstance(periods, bool) or periods <= 0:
        raise LoanError("periods must be a positive integer")
    fee_amount = _period_charge(fees, "fees")
    escrow_amount = _period_charge(escrow, "escrow")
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
        rows.append(ScheduleRow(period, payment, interest, principal_part, balance,
                                fee_amount, escrow_amount))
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
class LeaseSplitRow:
    """One finance-lease payment split: interest on the opening liability plus principal."""
    period: int
    date: str
    payment: Decimal
    interest: Decimal
    principal: Decimal
    closing_liability: Decimal
    source: str = ""
    kind: str = "scheduled"


def finance_lease_schedule(payment_rows, initial_liability, annual_rate):
    """Split dated lease payments into interest and principal using a caller-supplied rate.

    payment_rows carry date, amount (Decimal), source and kind (as from lease_schedule). The
    opening liability is the caller-supplied present value and annual_rate is a decimal fraction
    (0.12 means 12 percent). Interest is the opening liability times the monthly rate, rounded
    half-up; principal is the payment less interest. A payment
    below interest, a negative rate or a liability that does not clear to zero is refused so no
    unsupported finance-lease policy is assumed."""
    liability = _exact(initial_liability, "initial liability")
    rate = _exact(annual_rate, "annual rate")
    if liability <= 0:
        raise LoanError("initial liability must be positive")
    if rate < 0:
        raise LoanError("rate cannot be negative")
    if not payment_rows:
        raise LoanError("a finance lease needs at least one payment row")
    rows = []
    for index, item in enumerate(payment_rows, start=1):
        amount = _exact(item["amount"], "lease payment")
        if amount <= 0:
            raise LoanError("lease payment must be positive")
        interest = (liability * rate / 12).quantize(CENT, rounding=ROUND_HALF_UP)
        if amount < interest:
            raise LoanError(f"payment in period {index} is below the interest due; "
                            "no negative-amortization policy is assumed")
        principal = amount - interest
        if principal > liability:
            raise LoanError(f"payment in period {index} exceeds interest and the remaining liability; "
                            "no overpayment policy is assumed")
        liability -= principal
        rows.append(LeaseSplitRow(index, str(item["date"]), amount, interest, principal,
                                  liability, str(item.get("source", "")), str(item.get("kind", "scheduled"))))
    if liability != Decimal("0.00"):
        raise LoanError(f"finance lease payments leave {liability} on the liability; "
                        "supply a payment schedule that clears the initial liability")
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
    extra_principal: Decimal = Decimal("0.00")


def _level_payment(balance, monthly_rate, remaining):
    if monthly_rate == 0:
        return (balance / remaining).quantize(CENT, rounding=ROUND_HALF_UP)
    factor = monthly_rate * (1 + monthly_rate) ** remaining / ((1 + monthly_rate) ** remaining - 1)
    return (balance * factor).quantize(CENT, rounding=ROUND_HALF_UP)


def _extras(extra, periods):
    extras = {}
    if extra is None:
        return extras
    if not isinstance(extra, dict):
        raise LoanError("extra principal must be a mapping by period")
    for period, amount in extra.items():
        if not isinstance(period, int) or isinstance(period, bool) or not 1 <= period <= periods:
            raise LoanError(f"extra principal period {period!r} is outside 1..{periods}")
        value = _exact(amount, "extra principal")
        if value <= 0:
            raise LoanError("extra principal must be positive")
        extras[period] = value
    return extras


def variable_rate_schedule(principal, initial_rate, periods, changes, *, extra=None):
    """Schedule where the annual rate changes at given period numbers (2..periods).
    The level payment is recomputed at each reset from the remaining balance and periods.
    Optional extra principal by period is applied after the scheduled principal."""
    balance = _exact(principal, "principal")
    rate = _exact(initial_rate, "initial_rate")
    if balance <= 0:
        raise LoanError("principal must be positive")
    if not isinstance(periods, int) or isinstance(periods, bool) or periods <= 0:
        raise LoanError("periods must be a positive integer")
    if rate < 0:
        raise LoanError("rate cannot be negative")
    resets = {}
    for period, new_rate in changes.items():
        if not isinstance(period, int) or isinstance(period, bool) or not 2 <= period <= periods:
            raise LoanError(f"rate change period {period!r} must be within 2..{periods}")
        value = _exact(new_rate, "rate")
        if value < 0:
            raise LoanError("rate cannot be negative")
        resets[period] = value
    extras = _extras(extra, periods)
    rows, level = [], None
    for period in range(1, periods + 1):
        if period == 1 or period in resets:
            rate = resets.get(period, rate)
            level = _level_payment(balance, rate / 12, periods - period + 1)
        interest = (balance * rate / 12).quantize(CENT, rounding=ROUND_HALF_UP)
        principal_part = balance if period == periods else min(level - interest, balance)
        balance -= principal_part
        added = min(extras.get(period, Decimal("0")), balance)
        balance -= added
        rows.append(VariableRow(period, rate, interest + principal_part, interest, principal_part,
                                balance, added))
        if balance == 0:
            break
    return rows


@dataclass(frozen=True)
class SimpleInterestRow:
    """Equal-principal schedule with interest on the unpaid principal at the rate in force.
    Interest is not added to principal, so it is not compounded."""
    period: int
    rate: Decimal
    payment: Decimal
    interest: Decimal
    principal: Decimal
    closing_balance: Decimal
    extra_principal: Decimal = Decimal("0.00")


def simple_interest_schedule(principal, annual_rate, periods, changes=None, *, extra=None):
    """Simple-interest schedule: equal scheduled principal plus interest on the opening
    principal balance. A rate change period starts at 2..periods. Extra principal is applied
    after the scheduled principal. The last scheduled principal clears the remaining balance."""
    balance = _exact(principal, "principal")
    rate = _exact(annual_rate, "annual_rate")
    if balance <= 0:
        raise LoanError("principal must be positive")
    if rate < 0:
        raise LoanError("rate cannot be negative")
    if not isinstance(periods, int) or isinstance(periods, bool) or periods <= 0:
        raise LoanError("periods must be a positive integer")
    resets = {}
    for period, new_rate in (changes or {}).items():
        if not isinstance(period, int) or isinstance(period, bool) or not 2 <= period <= periods:
            raise LoanError(f"rate change period {period!r} must be within 2..{periods}")
        value = _exact(new_rate, "rate")
        if value < 0:
            raise LoanError("rate cannot be negative")
        resets[period] = value
    extras = _extras(extra, periods)
    level = (balance / periods).quantize(CENT, rounding=ROUND_HALF_UP)
    rows = []
    for period in range(1, periods + 1):
        rate = resets.get(period, rate)
        interest = (balance * rate / 12).quantize(CENT, rounding=ROUND_HALF_UP)
        scheduled = balance if period == periods else min(level, balance)
        balance -= scheduled
        added = min(extras.get(period, Decimal("0")), balance)
        balance -= added
        rows.append(SimpleInterestRow(period, rate, interest + scheduled, interest, scheduled,
                                      balance, added))
        if balance == 0:
            break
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


def reconcile_statement(rows, period, interest, principal, *, payment=None, closing_balance=None,
                        fees=None, escrow=None):
    """Compare one lender-statement period with the schedule. Differences are statement minus schedule.

    interest and principal are always compared. Optional payment, closing_balance, fees and escrow
    are compared only when the caller supplies them. A loan row's total_payment is principal plus
    interest plus any scheduled fees and escrow; principal is never silently treated as expense.
    """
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
    if payment is not None:
        checked = _finite_money(payment, "statement payment")
        scheduled = row.total_payment if hasattr(row, "total_payment") else (
            row.payment + getattr(row, "fees", Decimal("0.00")) + getattr(row, "escrow", Decimal("0.00")))
        if checked != scheduled:
            differences["payment"] = checked - scheduled
    if closing_balance is not None:
        checked = _finite_money(closing_balance, "statement closing balance")
        if checked != row.closing_balance:
            differences["closing_balance"] = checked - row.closing_balance
    if fees is not None:
        checked = _finite_money(fees, "statement fees")
        scheduled_fees = getattr(row, "fees", Decimal("0.00"))
        if checked != scheduled_fees:
            differences["fees"] = checked - scheduled_fees
    if escrow is not None:
        checked = _finite_money(escrow, "statement escrow")
        scheduled_escrow = getattr(row, "escrow", Decimal("0.00"))
        if checked != scheduled_escrow:
            differences["escrow"] = checked - scheduled_escrow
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

    def to_dict(self):
        return {"effective_on": self.effective_on.isoformat(), "annual_rate": str(self.annual_rate),
                "source": self.source}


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

    def to_payload(self):
        """JSON-able list of entries, suitable for saving on a loan record."""
        return [entry.to_dict() for entry in self.entries]

    @classmethod
    def from_payload(cls, payload):
        if payload is None:
            return cls()
        if not isinstance(payload, (list, tuple)):
            raise LoanError("saved assumption history must be a list")
        import datetime
        history = cls()
        for item in payload:
            if isinstance(item, AssumptionEntry):
                entry = item
            elif isinstance(item, dict):
                try:
                    effective = datetime.date.fromisoformat(str(item["effective_on"]))
                    rate = _finite_money(_exact(item["annual_rate"], "annual_rate"), "annual_rate")
                    source = str(item["source"])
                except (KeyError, TypeError, ValueError) as error:
                    raise LoanError(f"saved assumption history is damaged: {error}") from None
                entry = AssumptionEntry(effective, rate, source)
            else:
                raise LoanError("saved assumption history has a damaged entry")
            history = history.record(entry.effective_on, entry.annual_rate, entry.source)
        return history

    def csv(self):
        """CSV text of the assumption history: Effective on, Annual rate, Source."""
        import csv
        import io
        out = io.StringIO()
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(["Effective on", "Annual rate", "Source"])
        for entry in self.entries:
            writer.writerow([entry.effective_on.isoformat(), format(entry.annual_rate, "f"), entry.source])
        return out.getvalue()
