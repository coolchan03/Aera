"""Exact-decimal loan payment allocation with retained assumptions."""
from dataclasses import dataclass
from datetime import date
import calendar
from decimal import Decimal, InvalidOperation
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


class LoanSchedule:
    def __init__(self, loan_id, principal, annual_rate_percent, periods_per_year):
        if not isinstance(loan_id, str) or not loan_id.strip():
            raise LoanError("Loan ID is required.")
        if type(periods_per_year) is not int or periods_per_year <= 0:
            raise LoanError("Periods per year must be positive.")
        self.loan_id = loan_id.strip()
        self._principal = _decimal(principal, "Principal")
        if self._principal <= 0:
            raise LoanError("Principal must be positive.")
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

    @property
    def rate_history(self):
        return tuple(MappingProxyType(dict(item)) for item in self._rate_history)

    @property
    def payments(self):
        return tuple(self._payments)

    @property
    def reversals(self):
        return tuple(MappingProxyType(dict(record)) for record in self._reversals)

    def projected_schedule(self, payment_amount, start_date, periods):
        """Return a non-mutating amortization projection using retained rates."""
        payment = _decimal(payment_amount, "Projected payment")
        if payment <= 0 or not isinstance(start_date, date) or type(periods) is not int or periods < 1:
            raise LoanError("Projected payment, start date, and periods are invalid.")
        balance = self._principal
        result = []
        for index in range(periods):
            payment_date = self._add_months(start_date, index * self._months_per_period)
            rate = self._rate
            rate_source_id = None
            for record in self._rate_history:
                if record["effective_on"] <= payment_date:
                    rate = Decimal(record["annual_rate_percent"])
                    rate_source_id = record["source_id"]
            interest = (balance * rate / Decimal("100") /
                        Decimal(self._periods)).quantize(Decimal("0.01"))
            if payment <= interest and balance > 0:
                raise LoanError("Projected payment does not cover accrued interest.")
            principal = min(balance, payment - interest)
            result.append({"period": index + 1, "payment_date": payment_date,
                           "payment": _format(interest + principal),
                           "interest": _format(interest), "principal": _format(principal),
                           "remaining_principal": _format(balance - principal),
                           "rate_source_id": rate_source_id})
            balance -= principal
            if balance == 0:
                break
        return tuple(_freeze(item) for item in result)

    @staticmethod
    def _add_months(value, months):
        month_index = value.month - 1 + months
        year, month = value.year + month_index // 12, month_index % 12 + 1
        return date(year, month, min(value.day, calendar.monthrange(year, month)[1]))

    def set_rate(self, effective_on, annual_rate_percent, source_id):
        if not isinstance(effective_on, date) or not isinstance(source_id, str) or not source_id.strip():
            raise LoanError("Rate effective date and source ID are required.")
        rate = _decimal(annual_rate_percent, "Annual rate")
        if any(record["effective_on"] == effective_on for record in self._rate_history):
            raise LoanError("A rate is already recorded for this effective date.")
        source = source_id.strip()
        if source in self._source_ids:
            raise LoanError("A rate already uses this source ID.")
        if self._payments and effective_on <= self._payments[-1].payment_date:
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

    def _interest_for(self, payment_date):
        effective_rate = self._rate
        for record in self._rate_history:
            if record["effective_on"] <= payment_date:
                effective_rate = Decimal(record["annual_rate_percent"])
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
        if not isinstance(payment_date, date):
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
        if not isinstance(payment_date, date) or not isinstance(payment_id, str) or not payment_id.strip():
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
                             _format(fee_value), _format(escrow_value), source_key)
        self._payments.append(record)
        if source_key is not None:
            self._payment_sources.add(source_key)
            self._source_ids.add(source_key)
        return record

    def apply_payment(self, payment_date, amount, payment_id, *, extra_principal="0",
                      fee="0", escrow="0", source_id=None):
        if not isinstance(payment_date, date) or not isinstance(payment_id, str) or not payment_id.strip():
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
                             _format(payment_fee), _format(payment_escrow), source_key)
        self._payments.append(record)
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
                    set(self._source_ids))
        try:
            records = tuple(self.apply_payment(**item) for item in payments)
        except Exception:
            (self._principal, self._payments, self._payment_sources,
             self._source_ids) = snapshot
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
        return dict(reversal)
