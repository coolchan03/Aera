"""Invoice/bill settlement with payment lineage. Pure logic; postings go through the common boundary."""
from dataclasses import dataclass, replace, field
from decimal import Decimal


class SettlementError(ValueError):
    pass


@dataclass(frozen=True)
class PaymentApplication:
    payment_id: str
    amount: Decimal


@dataclass(frozen=True)
class CreditApplication:
    credit_id: str
    amount: Decimal


@dataclass(frozen=True)
class Invoice:
    invoice_id: str
    party_id: str
    total: Decimal
    payments: tuple = field(default=())
    credits: tuple = field(default=())

    @property
    def balance(self):
        applied = sum((p.amount for p in self.payments), Decimal("0"))
        applied += sum((c.amount for c in self.credits), Decimal("0"))
        return self.total - applied

    @property
    def status(self):
        if self.balance == self.total:
            return "open"
        return "paid" if self.balance == 0 else "partial"


def apply_payment(invoice, payment_id, amount):
    if isinstance(amount, bool) or not isinstance(amount, (str, Decimal)):
        raise SettlementError("amount must be a decimal string or Decimal")
    value = Decimal(amount)
    if not value.is_finite() or value <= 0:
        raise SettlementError("amount must be a positive finite decimal")
    if any(p.payment_id == payment_id for p in invoice.payments):
        raise SettlementError(f"payment {payment_id!r} already applied")
    if value > invoice.balance:
        raise SettlementError("payment exceeds open balance; record an overpayment/credit explicitly")
    return replace(invoice, payments=invoice.payments + (PaymentApplication(payment_id, value),))


def apply_credit(invoice, credit_id, amount):
    """Apply a credit memo to an invoice, with the same exactness rules as a payment."""
    if isinstance(amount, bool) or not isinstance(amount, (str, Decimal)):
        raise SettlementError("amount must be a decimal string or Decimal")
    value = Decimal(amount)
    if not value.is_finite() or value <= 0:
        raise SettlementError("amount must be a positive finite decimal")
    if any(c.credit_id == credit_id for c in invoice.credits):
        raise SettlementError(f"credit {credit_id!r} already applied")
    if value > invoice.balance:
        raise SettlementError("credit exceeds open balance")
    return replace(invoice, credits=invoice.credits + (CreditApplication(credit_id, value),))


@dataclass(frozen=True)
class FeeSettlement:
    invoice: Invoice
    fee: Decimal          # processor fee, to be recorded as its own expense
    net_deposit: Decimal  # gross - fee, what reaches the bank


def settle_with_fee(invoice, payment_id, gross, fee):
    """Settle at the gross amount; the fee is carried separately and never reduces the invoice."""
    if isinstance(fee, bool) or not isinstance(fee, (str, Decimal)):
        raise SettlementError("fee must be a decimal string or Decimal")
    fee_value = Decimal(fee)
    if not fee_value.is_finite() or fee_value < 0:
        raise SettlementError("fee must be a non-negative finite decimal")
    settled = apply_payment(invoice, payment_id, gross)
    gross_value = Decimal(gross)
    if fee_value > gross_value:
        raise SettlementError("fee exceeds the gross payment")
    return FeeSettlement(settled, fee_value, gross_value - fee_value)
