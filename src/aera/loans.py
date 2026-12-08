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
        self.assumptions = MappingProxyType({"annual_rate_percent": annual_rate_percent,
                                             "periods_per_year": str(periods_per_year)})
        self._payments = []
        self._payment_sources = set()
        self._source_ids = set()
        self._reversals = []
        self._reversal_ids = set()
        self._reversal_sources = set()

    @property
    def rate_history(self):
        return tuple(dict(item) for item in self._rate_history)

    @property
    def payments(self):
        return tuple(self._payments)

    @property
    def reversals(self):
        return tuple(dict(record) for record in self._reversals)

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
            for record in self._rate_history:
                if record["effective_on"] <= payment_date:
                    rate = Decimal(record["annual_rate_percent"])
            interest = (balance * rate / Decimal("100") /
                        Decimal(self._periods)).quantize(Decimal("0.01"))
            if payment <= interest and balance > 0:
                raise LoanError("Projected payment does not cover accrued interest.")
            principal = min(balance, payment - interest)
            result.append({"period": index + 1, "payment_date": payment_date,
                           "payment": _format(interest + principal),
                           "interest": _format(interest), "principal": _format(principal),
                           "remaining_principal": _format(balance - principal)})
            balance -= principal
            if balance == 0:
                break
        return tuple(result)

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
        effective_rate = self._rate
        for record in self._rate_history:
            if record["effective_on"] <= payment_date:
                effective_rate = Decimal(record["annual_rate_percent"])
        interest = (self._principal * effective_rate / Decimal("100") /
                    Decimal(self._periods)).quantize(Decimal("0.01"))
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
