"""Exact-decimal loan payment allocation with retained assumptions."""
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import date
import calendar
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
import hashlib
import json
from pathlib import Path
import sqlite3
from types import MappingProxyType


class LoanError(ValueError):
    pass


def _decimal(value, label):
    if not isinstance(value, str):
        raise LoanError(f"{label} must be an exact decimal string.")
    try:
        result = Decimal(value)
    except InvalidOperation as error:
        raise LoanError(f"{label} is invalid.") from error
    if not result.is_finite() or result < 0:
        raise LoanError(f"{label} must be nonnegative and finite.")
    return result


def _format(value):
    return format(value, "f")


def _freeze(value):
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    return value


@dataclass(frozen=True)
class LoanPayment:
    payment_id: str
    payment_date: date
    amount: str
    interest: str
    principal: str
    extra_principal: str
    fee: str = "0"
    escrow: str = "0"
    source_id: str | None = None
    allocation: str = "automatic"
    approved_by: str | None = None


_CENT = Decimal("0.01")
_INTEREST_METHODS = {"periodic", "simple_daily"}


def level_payment(principal, annual_rate_percent, periods_per_year, term_periods):
    """The level payment that repays a loan over a term, rounded to cents.

    Uses the standard annuity formula with the periodic rate r = annual rate /
    periods per year: payment = principal x r / (1 - (1 + r) ** -n). The last
    scheduled payment absorbs any rounding difference.
    """
    amount = _decimal(principal, "Principal")
    rate = _decimal(annual_rate_percent, "Annual rate")
    if amount <= 0:
        raise LoanError("Principal must be positive.")
    if type(periods_per_year) is not int or periods_per_year <= 0:
        raise LoanError("Periods per year must be positive.")
    if type(term_periods) is not int or term_periods <= 0:
        raise LoanError("Loan term must be a positive number of periods.")
    if rate == 0:
        return _format((amount / term_periods).quantize(_CENT, rounding=ROUND_HALF_UP))
    with localcontext() as context:
        context.prec = 50
        periodic = rate / Decimal(100) / Decimal(periods_per_year)
        payment = amount * periodic / (1 - (1 + periodic) ** -term_periods)
    return _format(payment.quantize(_CENT, rounding=ROUND_HALF_UP))


class LoanSchedule:
    def __init__(self, loan_id, principal, annual_rate_percent, periods_per_year, *,
                 interest_method="periodic", start_date=None, company_id=None):
        """A loan's terms, payments, rate changes and term revisions.

        interest_method "periodic" charges the annual rate divided by the
        number of periods on the outstanding principal at each payment, as a
        compound amortizing loan does. "simple_daily" charges simple interest
        on the outstanding principal for the actual days since the last
        payment (or start_date), on a 365-day year, rounded to cents.
        """
        if not isinstance(loan_id, str) or not loan_id.strip():
            raise LoanError("Loan ID is required.")
        if interest_method not in _INTEREST_METHODS:
            raise LoanError("Interest method must be periodic or simple_daily.")
        if interest_method == "simple_daily" and type(start_date) is not date:
            raise LoanError("A simple daily interest loan needs its start date.")
        if start_date is not None and type(start_date) is not date:
            raise LoanError("Loan start date must be a calendar date.")
        if company_id is not None and (not isinstance(company_id, str) or not company_id.strip()):
            raise LoanError("Loan company ID must be nonempty when supplied.")
        self.company_id = company_id.strip() if company_id else None
        self.interest_method = interest_method
        self.start_date = start_date
        self._ledger_receipts = {}
        self._ledger_reversals = {}
        if type(periods_per_year) is not int or periods_per_year <= 0:
            raise LoanError("Periods per year must be positive.")
        self.loan_id = loan_id.strip()
        self._principal = _decimal(principal, "Principal")
        if self._principal <= 0:
            raise LoanError("Principal must be positive.")
        self._original_principal = self._principal
        self._rate = _decimal(annual_rate_percent, "Annual rate")
        self._periods = periods_per_year
        if 12 % periods_per_year:
            raise LoanError("Periods per year must describe a monthly-compatible frequency.")
        self._months_per_period = 12 // periods_per_year
        self._rate_history = []
        self.assumptions = MappingProxyType({"annual_rate_percent": _format(self._rate),
                                             "periods_per_year": str(periods_per_year)})
        self._payments = []
        self._payment_sources = set()
        self._source_ids = set()
        self._reversals = []
        self._reversal_ids = set()
        self._reversal_sources = set()
        self._revisions = []
        self._split_policies = []
        self._events = []

    @property
    def rate_history(self):
        return tuple(MappingProxyType(dict(item)) for item in self._rate_history)

    @property
    def payments(self):
        return tuple(self._payments)

    @property
    def reversals(self):
        return tuple(MappingProxyType(dict(record)) for record in self._reversals)

    def projected_schedule(self, payment_amount, start_date, periods, *, fee="0", escrow="0",
                           extra_principal="0", extra_principal_by_period=None):
        """Return a non-mutating amortization projection using retained rates.

        payment_amount is each period's scheduled remittance, which also carries
        that period's fee and escrow. Extra principal is paid on top of it, either
        every period or only in the periods named in extra_principal_by_period.
        """
        payment = _decimal(payment_amount, "Projected payment")
        if payment <= 0 or type(start_date) is not date or type(periods) is not int or periods < 1:
            raise LoanError("Projected payment, start date, and periods are invalid.")
        period_fee = _decimal(fee, "Projected fee")
        period_escrow = _decimal(escrow, "Projected escrow")
        every_extra = _decimal(extra_principal, "Extra principal")
        by_period = {}
        if extra_principal_by_period is not None:
            if not isinstance(extra_principal_by_period, dict) or any(
                    type(key) is not int or not 1 <= key <= periods
                    for key in extra_principal_by_period):
                raise LoanError("Extra principal by period needs period numbers in the schedule.")
            by_period = {key: _decimal(value, "Extra principal")
                         for key, value in extra_principal_by_period.items()}
        balance = self._principal
        result = []
        accrued_through = self._last_accrual_date()
        for index in range(periods):
            payment_date = self._add_months(start_date, index * self._months_per_period)
            rate, rate_source_id = self._rate_on(payment_date)
            if self.interest_method == "simple_daily":
                interest = self._daily_interest(balance, accrued_through, payment_date)
                accrued_through = payment_date
            else:
                interest = (balance * rate / Decimal("100") /
                            Decimal(self._periods)).quantize(Decimal("0.01"))
            if payment - period_fee - period_escrow <= interest and balance > 0:
                raise LoanError("Projected payment does not cover accrued interest.")
            regular = min(balance, payment - interest - period_fee - period_escrow)
            extra = min(balance - regular, by_period.get(index + 1, every_extra)).quantize(_CENT)
            result.append({"period": index + 1, "payment_date": payment_date,
                           "payment": _format(interest + regular + period_fee + period_escrow),
                           "interest": _format(interest), "principal": _format(regular + extra),
                           "fee": _format(period_fee), "escrow": _format(period_escrow),
                           "extra_principal": _format(extra),
                           "remaining_principal": _format(balance - regular - extra),
                           "rate_source_id": rate_source_id})
            balance -= regular + extra
            if balance == 0:
                break
        return tuple(_freeze(item) for item in result)

    @staticmethod
    def _add_months(value, months):
        month_index = value.month - 1 + months
        year, month = value.year + month_index // 12, month_index % 12 + 1
        return date(year, month, min(value.day, calendar.monthrange(year, month)[1]))

    def set_rate(self, effective_on, annual_rate_percent, source_id):
        record = self._record_rate(effective_on, annual_rate_percent, source_id)
        self._events.append({"event": "rate", "effective_on": effective_on.isoformat(),
                             "annual_rate_percent": record["annual_rate_percent"],
                             "source_id": record["source_id"]})
        return record

    def _record_rate(self, effective_on, annual_rate_percent, source_id):
        if type(effective_on) is not date or not isinstance(source_id, str) or not source_id.strip():
            raise LoanError("Rate effective date and source ID are required.")
        rate = _decimal(annual_rate_percent, "Annual rate")
        if any(record["effective_on"] == effective_on for record in self._rate_history):
            raise LoanError("A rate is already recorded for this effective date.")
        source = source_id.strip()
        if source in self._source_ids:
            raise LoanError("A rate already uses this source ID.")
        live = self._live_payments()
        if live and effective_on <= live[-1].payment_date:
            raise LoanError("A rate cannot be effective on or before an applied payment.")
        record = {"effective_on": effective_on, "annual_rate_percent": _format(rate),
                  "source_id": source}
        self._rate_history.append(record)
        self._source_ids.add(source)
        self._rate_history.sort(key=lambda item: item["effective_on"])
        return dict(record)

    @property
    def principal(self):
        return _format(self._principal)

    def _rate_on(self, day):
        rate, source_id = self._rate, None
        for record in self._rate_history:
            if record["effective_on"] <= day:
                rate, source_id = Decimal(record["annual_rate_percent"]), record["source_id"]
        return rate, source_id

    def _live_payments(self):
        reversed_ids = {record["payment_id"] for record in self._reversals}
        return [payment for payment in self._payments if payment.payment_id not in reversed_ids]

    def _last_accrual_date(self):
        live = self._live_payments()
        return live[-1].payment_date if live else self.start_date

    def _daily_interest(self, balance, start, end):
        """Simple interest for the days after start through end, actual/365."""
        if end < start:
            raise LoanError("A payment cannot be dated before interest last accrued.")
        boundaries = sorted({start, end} | {record["effective_on"] for record in self._rate_history
                                            if start < record["effective_on"] < end})
        total = Decimal("0")
        for begin, finish in zip(boundaries, boundaries[1:]):
            rate, _source = self._rate_on(begin)
            total += balance * rate / Decimal(100) * Decimal((finish - begin).days) / Decimal(365)
        return total.quantize(_CENT, rounding=ROUND_HALF_UP)

    def _interest_for(self, payment_date):
        if self.interest_method == "simple_daily":
            return self._daily_interest(self._principal, self._last_accrual_date(), payment_date)
        effective_rate, _source = self._rate_on(payment_date)
        return (self._principal * effective_rate / Decimal("100") /
                Decimal(self._periods)).quantize(Decimal("0.01"))

    def _rate_source_for(self, payment_date):
        source_id = None
        for record in self._rate_history:
            if record["effective_on"] <= payment_date:
                source_id = record["source_id"]
        return source_id

    def suggest_allocation(self, payment_date, amount, *, fee="0", escrow="0"):
        """Return a non-mutating automatic allocation for review."""
        if type(payment_date) is not date:
            raise LoanError("Payment date is required.")
        payment = _decimal(amount, "Payment")
        if payment <= 0:
            raise LoanError("Payment must be positive.")
        payment_fee = _decimal(fee, "Fee")
        payment_escrow = _decimal(escrow, "Escrow")
        interest = self._interest_for(payment_date)
        principal = payment - interest - payment_fee - payment_escrow
        if principal < 0:
            raise LoanError("Payment does not cover accrued interest and charges.")
        principal = min(self._principal, principal)
        return _freeze({"amount": _format(payment), "interest": _format(interest),
                        "principal": _format(principal), "fee": _format(payment_fee),
                        "escrow": _format(payment_escrow), "extra_principal": "0",
                        "rate_source_id": self._rate_source_for(payment_date)})

    def apply_allocated_payment(self, payment_date, amount, payment_id, *, interest,
                                principal, fee="0", escrow="0", source_id=None,
                                approved_by=None):
        """Apply a manually reviewed allocation after explicit approval."""
        if type(payment_date) is not date or not isinstance(payment_id, str) or not payment_id.strip():
            raise LoanError("Payment date and ID are required.")
        if not isinstance(approved_by, str) or not approved_by.strip():
            raise LoanError("Manual loan allocations require approval.")
        payment_value = _decimal(amount, "Payment")
        if payment_value <= 0:
            raise LoanError("Payment must be positive.")
        interest_value = _decimal(interest, "Interest")
        principal_value = _decimal(principal, "Principal allocation")
        fee_value = _decimal(fee, "Fee")
        escrow_value = _decimal(escrow, "Escrow")
        if payment_value != interest_value + principal_value + fee_value + escrow_value:
            raise LoanError("Loan allocation must equal the payment amount.")
        payment_key = payment_id.strip()
        if self.start_date is not None and payment_date < self.start_date:
            raise LoanError("A payment cannot be dated before the loan starts.")
        if any(record.payment_id == payment_key for record in self._payments):
            raise LoanError("Payment ID was already applied.")
        if self._payments and payment_date < self._payments[-1].payment_date:
            raise LoanError("Payments must be applied in chronological order.")
        if principal_value > self._principal:
            raise LoanError("Payment exceeds outstanding principal.")
        source_key = source_id.strip() if isinstance(source_id, str) else source_id
        if source_id is not None and (not isinstance(source_id, str) or not source_key):
            raise LoanError("Payment source ID must be nonempty when supplied.")
        if source_key is not None and source_key in self._source_ids:
            raise LoanError("Payment source ID was already recorded.")
        self._principal -= principal_value
        record = LoanPayment(payment_key, payment_date, _format(payment_value),
                             _format(interest_value), _format(principal_value), "0",
                             _format(fee_value), _format(escrow_value), source_key,
                             allocation="manual", approved_by=approved_by.strip())
        self._payments.append(record)
        self._events.append({"event": "manual_payment", "payment_date": payment_date.isoformat(),
                             "amount": record.amount, "payment_id": payment_key,
                             "interest": record.interest, "principal": record.principal,
                             "fee": record.fee, "escrow": record.escrow, "source_id": source_key,
                             "approved_by": record.approved_by})
        if source_key is not None:
            self._payment_sources.add(source_key)
            self._source_ids.add(source_key)
        return record

    def apply_payment(self, payment_date, amount, payment_id, *, extra_principal="0",
                      fee="0", escrow="0", source_id=None, _policy=None):
        if type(payment_date) is not date or not isinstance(payment_id, str) or not payment_id.strip():
            raise LoanError("Payment date and ID are required.")
        payment = _decimal(amount, "Payment")
        if payment <= 0:
            raise LoanError("Payment must be positive.")
        extra = _decimal(extra_principal, "Extra principal")
        payment_fee = _decimal(fee, "Fee")
        payment_escrow = _decimal(escrow, "Escrow")
        source_key = source_id.strip() if isinstance(source_id, str) else source_id
        if source_id is not None and (not isinstance(source_id, str) or not source_key):
            raise LoanError("Payment source ID must be nonempty when supplied.")
        if any(record.payment_id == payment_id.strip() for record in self._payments):
            raise LoanError("Payment ID was already applied.")
        if self.start_date is not None and payment_date < self.start_date:
            raise LoanError("A payment cannot be dated before the loan starts.")
        if self._payments and payment_date < self._payments[-1].payment_date:
            raise LoanError("Payments must be applied in chronological order.")
        if source_key is not None and source_key in self._source_ids:
            raise LoanError("Payment source ID was already recorded.")
        interest = self._interest_for(payment_date)
        regular_principal = payment - interest - payment_fee - payment_escrow
        if regular_principal < 0:
            raise LoanError("Payment does not cover accrued interest.")
        principal_reduction = regular_principal + extra
        if principal_reduction > self._principal:
            raise LoanError("Payment exceeds outstanding principal.")
        self._principal -= principal_reduction
        record = LoanPayment(payment_id.strip(), payment_date, _format(payment),
                             _format(interest), _format(principal_reduction), _format(extra),
                             _format(payment_fee), _format(payment_escrow), source_key,
                             *(("approved_rule", _policy["approved_by"]) if _policy else ()))
        self._payments.append(record)
        if _policy is None:
            self._events.append({"event": "payment", "payment_date": payment_date.isoformat(),
                                 "amount": record.amount, "payment_id": record.payment_id,
                                 "extra_principal": record.extra_principal, "fee": record.fee,
                                 "escrow": record.escrow, "source_id": source_key})
        if source_key is not None:
            self._payment_sources.add(source_key)
            self._source_ids.add(source_key)
        return record

    def apply_payment_batch(self, payments):
        """Apply a nonempty batch of payments atomically in supplied order."""
        if not isinstance(payments, (list, tuple)) or not payments:
            raise LoanError("Payment batch must be a nonempty list or tuple.")
        allowed = {"payment_date", "amount", "payment_id", "extra_principal",
                   "fee", "escrow", "source_id"}
        if any(not isinstance(item, dict) or set(item) - allowed or
               not {"payment_date", "amount", "payment_id"}.issubset(item)
               for item in payments):
            raise LoanError("Each payment batch item must contain valid payment fields.")
        snapshot = (self._principal, list(self._payments), set(self._payment_sources),
                    set(self._source_ids), list(self._events))
        try:
            records = tuple(self.apply_payment(**item) for item in payments)
        except Exception:
            (self._principal, self._payments, self._payment_sources,
             self._source_ids, self._events) = snapshot
            raise
        return records

    def reverse_payment(self, payment_id, reversal_id, source_id):
        if not isinstance(payment_id, str) or not payment_id.strip():
            raise LoanError("Payment ID is required.")
        if not isinstance(reversal_id, str) or not reversal_id.strip():
            raise LoanError("Reversal ID is required.")
        if not isinstance(source_id, str) or not source_id.strip():
            raise LoanError("Reversal source ID is required.")
        payment_key, reversal_key, source_key = payment_id.strip(), reversal_id.strip(), source_id.strip()
        payment = next((item for item in self._payments if item.payment_id == payment_key), None)
        if payment is None:
            raise LoanError("Payment was not found.")
        if any(record["payment_id"] == payment_key for record in self._reversals):
            raise LoanError("Payment was already reversed.")
        if payment_key in self._ledger_receipts and payment_key not in self._ledger_reversals:
            raise LoanError("This payment is posted to the ledger; reverse the journal first.")
        if reversal_key in self._reversal_ids or source_key in self._source_ids:
            raise LoanError("Reversal identity was already recorded.")
        if any(item.payment_id != payment_key and not any(
                record["payment_id"] == item.payment_id for record in self._reversals)
                for item in self._payments[self._payments.index(payment) + 1:]):
            raise LoanError("Only the latest unreversed payment can be reversed.")
        self._principal += Decimal(payment.principal)
        reversal = {"payment_id": payment_key, "reversal_id": reversal_key,
                    "source_id": source_key, "principal_restored": payment.principal}
        self._reversals.append(reversal)
        self._reversal_ids.add(reversal_key)
        self._reversal_sources.add(source_key)
        self._source_ids.add(source_key)
        self._events.append({"event": "reversal", "payment_id": payment_key,
                             "reversal_id": reversal_key, "source_id": source_key})
        return dict(reversal)

    @property
    def original_principal(self):
        return _format(self._original_principal)

    @property
    def term_history(self):
        """Every revision of the loan's terms, oldest first, with the schedule it projected."""
        return tuple(_freeze(dict(item)) for item in self._revisions)

    def revise_terms(self, *, revision_id, effective_on, first_payment_on, source_id, reason,
                     annual_rate_percent=None, payment_amount=None, term_periods=None):
        """Record new terms without changing any payment already applied.

        The new rate, when given, applies from effective_on like any dated rate
        change. The scheduled payment is either the payment_amount given or the
        level payment that repays the outstanding principal over term_periods.
        The projection made under the new terms is kept with the revision, so
        every earlier schedule stays readable after later revisions.
        """
        if not all(isinstance(value, str) and value.strip() for value in (revision_id, source_id, reason)):
            raise LoanError("A revision ID, source ID and reason are required.")
        if type(effective_on) is not date or type(first_payment_on) is not date:
            raise LoanError("Revision dates must be calendar dates.")
        if first_payment_on < effective_on:
            raise LoanError("The first payment under new terms cannot come before they take effect.")
        if (payment_amount is None) == (term_periods is None):
            raise LoanError("Give either the new payment amount or the remaining term, not both.")
        if any(item["revision_id"] == revision_id.strip() for item in self._revisions):
            raise LoanError("Revision ID was already recorded.")
        if self._revisions and effective_on <= date.fromisoformat(self._revisions[-1]["effective_on"]):
            raise LoanError("Term revisions must take effect in date order.")
        live = self._live_payments()
        if live and effective_on <= live[-1].payment_date:
            raise LoanError("New terms cannot take effect on or before an applied payment.")
        snapshot = (list(self._rate_history), set(self._source_ids))
        try:
            if annual_rate_percent is not None:
                self._record_rate(effective_on, annual_rate_percent, source_id)
            elif source_id.strip() in self._source_ids:
                raise LoanError("A revision source ID cannot reuse other loan evidence.")
            else:
                self._source_ids.add(source_id.strip())
            rate, _rate_source = self._rate_on(effective_on)
            remaining = (term_periods if term_periods is not None else 0)
            if payment_amount is None:
                payment = level_payment(_format(self._principal), _format(rate), self._periods, term_periods)
                if self.interest_method == "simple_daily":
                    payment = self._solve_daily_payment(payment, first_payment_on, term_periods)
            else:
                payment = _format(_decimal(payment_amount, "Scheduled payment"))
            projection = [dict(row) for row in self.projected_schedule(
                payment, first_payment_on, remaining or 12 * 100 // self._months_per_period)]
            if term_periods is not None:
                if len(projection) == term_periods and Decimal(projection[-1]["remaining_principal"]) > 0:
                    # The last scheduled payment absorbs the cents left by rounding.
                    last = projection[-1]
                    left = Decimal(last["remaining_principal"])
                    if left > Decimal("0.01") * term_periods:
                        raise LoanError("The level payment leaves more than rounding on the last "
                                        "payment; review the terms before recording them.")
                    last["principal"] = _format(Decimal(last["principal"]) + left)
                    last["payment"] = _format(Decimal(last["payment"]) + left)
                    last["remaining_principal"] = _format(Decimal("0.00"))
            elif Decimal(projection[-1]["remaining_principal"]) > 0:
                raise LoanError("The scheduled payment does not repay the loan within 100 years.")
        except Exception:
            self._rate_history, self._source_ids = snapshot
            raise
        revision = {"revision_id": revision_id.strip(), "effective_on": effective_on.isoformat(),
                    "first_payment_on": first_payment_on.isoformat(), "source_id": source_id.strip(),
                    "reason": reason.strip(), "annual_rate_percent": _format(rate),
                    "scheduled_payment": payment, "outstanding_principal": _format(self._principal),
                    "term_periods": term_periods,
                    "projection": [{key: (value.isoformat() if isinstance(value, date) else value)
                                    for key, value in row.items()} for row in projection]}
        self._revisions.append(revision)
        self._events.append({"event": "revision", "revision_id": revision["revision_id"],
                             "effective_on": revision["effective_on"],
                             "first_payment_on": revision["first_payment_on"],
                             "source_id": revision["source_id"], "reason": revision["reason"],
                             "annual_rate_percent": (None if annual_rate_percent is None
                                                     else _format(_decimal(annual_rate_percent, "Annual rate"))),
                             "payment_amount": None if payment_amount is None else payment,
                             "term_periods": term_periods})
        return _freeze(dict(revision))

    def _repays(self, payment, first_payment_on, term_periods):
        try:
            rows = self.projected_schedule(_format(payment), first_payment_on, term_periods)
        except LoanError:
            return False
        return Decimal(rows[-1]["remaining_principal"]) == 0

    def _solve_daily_payment(self, estimate, first_payment_on, term_periods):
        """The smallest payment, to the cent, that repays a daily-interest loan in the term."""
        low, high = Decimal("0.01"), Decimal(estimate)
        while not self._repays(high, first_payment_on, term_periods):
            low, high = high, high * 2
        while high - low > Decimal("0.01"):
            middle = ((low + high) / 2).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if middle in (low, high):
                break
            if self._repays(middle, first_payment_on, term_periods):
                high = middle
            else:
                low = middle
        return _format(high)

    @property
    def split_policies(self):
        return tuple(_freeze(dict(item)) for item in self._split_policies)

    def approve_automatic_split(self, *, policy_id, effective_on, payment_amount, fee="0",
                                escrow="0", approved_by, source_id):
        """Approve applying bank payments of exactly this amount without review.

        Interest is still worked out by the loan on each payment date; the rule
        fixes only the expected remittance and its fee and escrow parts.
        """
        if not isinstance(policy_id, str) or not policy_id.strip() or type(effective_on) is not date:
            raise LoanError("A split rule needs an ID and the date it starts.")
        if not isinstance(approved_by, str) or not approved_by.strip():
            raise LoanError("An automatic split rule needs the name of whoever approved it.")
        if any(item["policy_id"] == policy_id.strip() for item in self._split_policies):
            raise LoanError("Split rule ID already exists.")
        if any(item["effective_on"] == effective_on for item in self._split_policies):
            raise LoanError("Another split rule already starts on that date.")
        amount = _decimal(payment_amount, "Rule payment")
        rule_fee, rule_escrow = _decimal(fee, "Rule fee"), _decimal(escrow, "Rule escrow")
        if amount <= rule_fee + rule_escrow:
            raise LoanError("The rule's payment must be more than its fee and escrow.")
        source_key = source_id.strip() if isinstance(source_id, str) else ""
        if not source_key or source_key in self._source_ids:
            raise LoanError("A split rule needs its own unused source ID.")
        policy = {"policy_id": policy_id.strip(), "effective_on": effective_on,
                  "payment_amount": _format(amount), "fee": _format(rule_fee),
                  "escrow": _format(rule_escrow), "approved_by": approved_by.strip(),
                  "source_id": source_key}
        self._split_policies.append(policy)
        self._split_policies.sort(key=lambda item: item["effective_on"])
        self._source_ids.add(source_key)
        self._events.append({"event": "split_policy", **policy, "effective_on": effective_on.isoformat()})
        return _freeze(dict(policy))

    def split_bank_payment(self, payment_date, amount, payment_id, *, source_id):
        """Split an imported bank payment: apply it when an approved rule covers the
        exact amount, otherwise return the suggested split for a person to review."""
        if type(payment_date) is not date:
            raise LoanError("Payment date is required.")
        rule = next((item for item in reversed(self._split_policies)
                     if item["effective_on"] <= payment_date), None)
        paid = _decimal(amount, "Payment")
        if rule is not None and paid == Decimal(rule["payment_amount"]):
            record = self.apply_payment(payment_date, amount, payment_id, fee=rule["fee"],
                                        escrow=rule["escrow"], source_id=source_id, _policy=rule)
            self._events.append({"event": "rule_payment", "payment_date": payment_date.isoformat(),
                                 "amount": record.amount, "payment_id": record.payment_id,
                                 "source_id": record.source_id})
            return _freeze({"status": "applied", "policy_id": rule["policy_id"],
                            "payment": {"payment_id": record.payment_id, "interest": record.interest,
                                        "principal": record.principal, "fee": record.fee,
                                        "escrow": record.escrow}})
        suggestion = self.suggest_allocation(payment_date, amount,
                                             fee=rule["fee"] if rule else "0",
                                             escrow=rule["escrow"] if rule else "0")
        reason = ("No approved split rule covers this date." if rule is None else
                  f"The amount differs from the approved {rule['payment_amount']}.")
        return _freeze({"status": "needs_review", "reason": reason, "suggestion": dict(suggestion)})

    def reconcile_lender_statement(self, lines):
        """Compare a lender statement's payment splits with the payments applied here.

        Each line names a payment_id and the lender's interest, principal, fee,
        escrow and, optionally, ending_balance. Lines are matched by payment ID
        in order; every applied payment must appear once and every line must
        match one applied payment.
        """
        if not isinstance(lines, (tuple, list)) or not lines:
            raise LoanError("A lender statement needs at least one payment line.")
        fields = ("interest", "principal", "fee", "escrow")
        live = self._live_payments()
        balances, balance = {}, self._original_principal
        for payment in live:
            balance -= Decimal(payment.principal)
            balances[payment.payment_id] = balance
        recorded = {payment.payment_id: payment for payment in live}
        rows, seen = [], set()
        for line in lines:
            if not isinstance(line, dict) or not {"payment_id", *fields} <= set(line) or set(line) - {
                    "payment_id", "ending_balance", *fields}:
                raise LoanError("Each statement line needs a payment ID and its interest, principal, "
                                "fee and escrow.")
            payment_id = line["payment_id"].strip() if isinstance(line["payment_id"], str) else ""
            if not payment_id or payment_id in seen:
                raise LoanError("Statement lines need unique payment IDs.")
            seen.add(payment_id)
            payment = recorded.get(payment_id)
            differences = {}
            if payment is None:
                differences["payment"] = "not applied in Aera"
            else:
                for field in fields:
                    stated = _decimal(line[field], f"Statement {field}")
                    if stated != Decimal(getattr(payment, field)):
                        differences[field] = {"statement": _format(stated),
                                              "recorded": getattr(payment, field)}
                if "ending_balance" in line:
                    stated = _decimal(line["ending_balance"], "Statement ending balance")
                    if stated != balances[payment_id]:
                        differences["ending_balance"] = {"statement": _format(stated),
                                                         "recorded": _format(balances[payment_id])}
            rows.append(_freeze({"payment_id": payment_id, "matches": not differences,
                                 "differences": differences}))
        missing = tuple(payment.payment_id for payment in live if payment.payment_id not in seen)
        return _freeze({"loan_id": self.loan_id, "lines": list(rows),
                        "payments_missing_from_statement": list(missing),
                        "reconciled": not missing and all(row["matches"] for row in rows)})

    @property
    def ledger_receipts(self):
        return MappingProxyType({key: MappingProxyType(dict(value))
                                 for key, value in self._ledger_receipts.items()})

    def payment_journal_splits(self, payment_id, *, cash_account_id, loan_account_id,
                               interest_account_id, fee_account_id=None, escrow_account_id=None):
        """The balanced journal for one applied payment, as (account, value, memo) lines.

        Principal always reduces the loan account and never goes to an expense
        account; interest, fees and escrow each go to their own account, and
        cash is credited with the whole payment.
        """
        payment = next((item for item in self._live_payments() if item.payment_id == payment_id), None)
        if payment is None:
            raise LoanError("Only an applied, unreversed payment can be posted.")
        accounts = {"cash": cash_account_id, "loan": loan_account_id, "interest": interest_account_id,
                    "fee": fee_account_id, "escrow": escrow_account_id}
        for role in ("cash", "loan", "interest"):
            if not isinstance(accounts[role], str) or not accounts[role].strip():
                raise LoanError(f"The {role} account is required to post a loan payment.")
        for role, amount in (("fee", payment.fee), ("escrow", payment.escrow)):
            if Decimal(amount) > 0 and (not isinstance(accounts[role], str) or not accounts[role].strip()):
                raise LoanError(f"This payment has a {role}, so its {role} account is required.")
        used = [accounts[role].strip() for role in ("cash", "loan", "interest")]
        used += [accounts[role].strip() for role, amount in (("fee", payment.fee), ("escrow", payment.escrow))
                 if Decimal(amount) > 0]
        if accounts["loan"].strip() in used[:1] + used[2:]:
            raise LoanError("Loan principal must post to its own loan account, never to cash or an expense.")
        memo = f"Loan {self.loan_id} payment {payment.payment_id}"
        lines = [(accounts["loan"].strip(), payment.principal, f"{memo} principal"),
                 (accounts["interest"].strip(), payment.interest, f"{memo} interest")]
        if Decimal(payment.fee) > 0:
            lines.append((accounts["fee"].strip(), payment.fee, f"{memo} fee"))
        if Decimal(payment.escrow) > 0:
            lines.append((accounts["escrow"].strip(), payment.escrow, f"{memo} escrow"))
        lines = [line for line in lines if Decimal(line[1]) != 0]
        # Extra principal is paid on top of the scheduled amount, so cash covers both.
        cash = _format(Decimal(payment.amount) + Decimal(payment.extra_principal))
        lines.append((accounts["cash"].strip(), "-" + cash, f"{memo} cash"))
        return tuple(lines)

    def record_ledger_receipt(self, payment_id, receipt):
        """Keep the native ledger receipt for a posted payment; a retry must match it."""
        payment = next((item for item in self._live_payments() if item.payment_id == payment_id), None)
        if payment is None:
            raise LoanError("Only an applied, unreversed payment can carry a ledger receipt.")
        required = {"command_id", "generation", "payload_hash", "native_transaction_id",
                    "posted_on", "splits"}
        if not isinstance(receipt, dict) or set(receipt) != required:
            raise LoanError("A loan ledger receipt has an unsupported shape.")
        record = json.loads(json.dumps(receipt, sort_keys=True))
        if record["posted_on"] != payment.payment_date.isoformat():
            raise LoanError("A loan payment posts on its payment date.")
        prior = self._ledger_receipts.get(payment_id)
        if prior is not None:
            if prior != record:
                raise LoanError("This loan payment already has a different ledger receipt.")
            return MappingProxyType(dict(prior))
        self._ledger_receipts[payment_id] = record
        self._events.append({"event": "ledger_receipt", "payment_id": payment_id, "receipt": record})
        return MappingProxyType(dict(record))

    @property
    def ledger_reversals(self):
        return MappingProxyType({key: MappingProxyType(dict(value))
                                 for key, value in self._ledger_reversals.items()})

    def record_ledger_reversal(self, payment_id, receipt):
        """Keep the receipt of the journal that reverses a posted payment."""
        if payment_id not in self._ledger_receipts:
            raise LoanError("Only a payment posted to the ledger has a journal to reverse.")
        required = {"command_id", "generation", "payload_hash", "native_transaction_id",
                    "posted_on", "splits"}
        if not isinstance(receipt, dict) or set(receipt) != required:
            raise LoanError("A loan ledger reversal receipt has an unsupported shape.")
        record = json.loads(json.dumps(receipt, sort_keys=True))
        original = {(split["account_id"], Decimal(split["value"]))
                    for split in self._ledger_receipts[payment_id]["splits"]}
        reversed_lines = {(split["account_id"], -Decimal(split["value"])) for split in record["splits"]}
        if original != reversed_lines:
            raise LoanError("The reversal must be the exact inverse of the posted payment.")
        prior = self._ledger_reversals.get(payment_id)
        if prior is not None:
            if prior != record:
                raise LoanError("This loan payment already has a different ledger reversal.")
            return MappingProxyType(dict(prior))
        self._ledger_reversals[payment_id] = record
        self._events.append({"event": "ledger_reversal", "payment_id": payment_id, "receipt": record})
        return MappingProxyType(dict(record))

    def to_payload(self):
        """The loan's opening terms and every change in the order it happened."""
        return {"schema_version": 1, "loan_id": self.loan_id,
                "original_principal": _format(self._original_principal),
                "annual_rate_percent": _format(self._rate), "periods_per_year": self._periods,
                "interest_method": self.interest_method,
                "start_date": self.start_date.isoformat() if self.start_date else None,
                "company_id": self.company_id,
                "events": [dict(event) for event in self._events]}

    @classmethod
    def from_payload(cls, payload):
        """Rebuild a loan by replaying each saved change through the same checks."""
        if not isinstance(payload, dict) or payload.get("schema_version") != 1:
            raise LoanError("Saved loan has an unsupported shape.")
        try:
            loan = cls(payload["loan_id"], payload["original_principal"], payload["annual_rate_percent"],
                       payload["periods_per_year"], interest_method=payload["interest_method"],
                       start_date=(date.fromisoformat(payload["start_date"])
                                   if payload["start_date"] else None),
                       company_id=payload["company_id"])
            for event in payload["events"]:
                args = {key: value for key, value in event.items() if key != "event"}
                for key in ("effective_on", "payment_date", "first_payment_on"):
                    if key in args:
                        args[key] = date.fromisoformat(args[key])
                handler = {"rate": loan.set_rate, "payment": loan.apply_payment,
                           "split_policy": loan.approve_automatic_split,
                           "rule_payment": lambda **values: loan.split_bank_payment(
                               values.pop("payment_date"), values.pop("amount"),
                               values.pop("payment_id"), **values),
                           "manual_payment": loan.apply_allocated_payment,
                           "reversal": loan.reverse_payment, "revision": loan.revise_terms,
                           "ledger_receipt": loan.record_ledger_receipt,
                           "ledger_reversal": loan.record_ledger_reversal}[event["event"]]
                handler(**args)
        except LoanError:
            raise
        except (KeyError, TypeError, ValueError, AttributeError) as error:
            raise LoanError("Saved loan is incomplete or invalid.") from error
        if loan.to_payload() != payload:
            raise LoanError("Saved loan does not match its replayed history.")
        return loan


class SQLiteLoanStore:
    """Revision-checked, integrity-hashed storage for loan schedules."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as connection:
            with connection:
                connection.execute(
                    "CREATE TABLE IF NOT EXISTS loan_state (loan_id TEXT PRIMARY KEY, "
                    "revision INTEGER NOT NULL, payload TEXT NOT NULL, digest TEXT NOT NULL)")

    def load(self, loan_id):
        with closing(sqlite3.connect(self.path, timeout=10)) as connection:
            row = connection.execute("SELECT revision,payload,digest FROM loan_state WHERE loan_id=?",
                                     (loan_id,)).fetchone()
        if row is None:
            raise LoanError("Loan was not found.")
        revision, payload, digest = row
        if hashlib.sha256(payload.encode("utf-8")).hexdigest() != digest:
            raise LoanError("Stored loan failed integrity verification.")
        try:
            loan = LoanSchedule.from_payload(json.loads(payload))
        except json.JSONDecodeError as error:
            raise LoanError("Stored loan is invalid.") from error
        loan._store_revision = revision
        return loan

    def save(self, loan):
        if not isinstance(loan, LoanSchedule):
            raise LoanError("A loan schedule is required.")
        expected = getattr(loan, "_store_revision", 0)
        encoded = json.dumps(loan.to_payload(), sort_keys=True, separators=(",", ":"), allow_nan=False)
        digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
        try:
            with closing(sqlite3.connect(self.path, timeout=10)) as connection:
                with connection:
                    connection.execute("BEGIN IMMEDIATE")
                    row = connection.execute("SELECT revision FROM loan_state WHERE loan_id=?",
                                             (loan.loan_id,)).fetchone()
                    actual = row[0] if row else 0
                    if actual != expected:
                        raise LoanError("Loan changed since it was opened; reload before saving.")
                    connection.execute(
                        "INSERT INTO loan_state VALUES (?,?,?,?) ON CONFLICT(loan_id) DO UPDATE SET "
                        "revision=excluded.revision,payload=excluded.payload,digest=excluded.digest",
                        (loan.loan_id, actual + 1, encoded, digest))
        except sqlite3.Error as error:
            raise LoanError("Loan could not be saved.") from error
        loan._store_revision = actual + 1
        return actual + 1
