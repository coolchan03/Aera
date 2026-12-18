"""Invoice/bill settlement with payment lineage. Pure logic; postings go through the common boundary."""
from dataclasses import dataclass, replace, field
from datetime import date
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
class RefundApplication:
    refund_id: str
    payment_id: str
    amount: Decimal


@dataclass(frozen=True)
class Invoice:
    invoice_id: str
    party_id: str
    total: Decimal
    payments: tuple = field(default=())
    credits: tuple = field(default=())
    refunds: tuple = field(default=())

    @property
    def balance(self):
        applied = sum((p.amount for p in self.payments), Decimal("0"))
        applied += sum((c.amount for c in self.credits), Decimal("0"))
        applied -= sum((r.amount for r in self.refunds), Decimal("0"))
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


def refund_payment(invoice, payment_id, refund_id, amount):
    """Reverse part or all of one payment; the invoice balance reopens by the refunded amount."""
    if isinstance(amount, bool) or not isinstance(amount, (str, Decimal)):
        raise SettlementError("amount must be a decimal string or Decimal")
    value = Decimal(amount)
    if not value.is_finite() or value <= 0:
        raise SettlementError("amount must be a positive finite decimal")
    payment = next((p for p in invoice.payments if p.payment_id == payment_id), None)
    if payment is None:
        raise SettlementError(f"unknown payment {payment_id!r}")
    if any(r.refund_id == refund_id for r in invoice.refunds):
        raise SettlementError(f"refund {refund_id!r} already applied")
    refunded = sum((r.amount for r in invoice.refunds if r.payment_id == payment_id), Decimal("0"))
    if value > payment.amount - refunded:
        raise SettlementError("refund exceeds the unrefunded part of the payment")
    return replace(invoice, refunds=invoice.refunds + (RefundApplication(refund_id, payment_id, value),))


@dataclass(frozen=True)
class Allocation:
    item_id: str
    amount: Decimal


@dataclass(frozen=True)
class DepositResult:
    gross: Decimal
    fee: Decimal
    allocations: tuple
    unapplied: Decimal


@dataclass(frozen=True)
class PartyCenter:
    party: str
    as_of: str
    total: Decimal
    buckets: dict = field(default_factory=dict)


def _require_money(*values):
    for value in values:
        if type(value) is not Decimal:
            raise TypeError("Monetary values must be Decimal, not %s" % type(value).__name__)


def allocate_deposit(gross, open_items, party, merchant_fee=Decimal("0")):
    """Apply the GROSS deposit oldest-first. The merchant fee is an expense, not a reduction of the
    customer's invoice, so invoices clear by gross; the fee is carried on the result. Any gross left
    after all open items is returned as unapplied (a customer credit)."""
    _require_money(gross, merchant_fee)
    if gross < 0 or merchant_fee < 0:
        raise ValueError("Gross and fee must be non-negative")
    if merchant_fee > gross:
        raise ValueError("Merchant fee cannot exceed the gross deposit")
    candidates = sorted(
        (i for i in open_items if i["party"] == party and i["balance"] > 0),
        key=lambda i: (date.fromisoformat(i["date"]), i["id"]))
    allocations = []
    remaining = gross
    for item in candidates:
        if remaining == 0:
            break
        applied = min(item["balance"], remaining)
        allocations.append(Allocation(item["id"], applied))
        remaining -= applied
    return DepositResult(gross=gross, fee=merchant_fee,
                         allocations=tuple(allocations), unapplied=remaining)


def _bucket_edges(bounds):
    """Yield (label, upper_or_None) pairs for ascending aging bounds, e.g. (30, 60)."""
    edges = []
    lower = 0
    for upper in bounds:
        start = 0 if lower == 0 else lower + 1
        edges.append((f"{start}-{upper}", upper))
        lower = upper
    edges.append((f"{lower + 1}+", None))
    return edges


def _bucket_label(age_days, edges):
    for label, upper in edges:
        if upper is None or age_days <= upper:
            return label
    raise AssertionError("unreachable: final edge is open-ended")


def party_center(party, open_items, as_of, buckets=(30, 60, 90)):
    as_of_date = date.fromisoformat(as_of)
    edges = _bucket_edges(tuple(buckets))
    totals = {label: Decimal("0") for label, _ in edges}
    total = Decimal("0")
    for item in open_items:
        if item["party"] != party:
            continue
        posted = date.fromisoformat(item["date"])
        if posted > as_of_date:
            continue
        _require_money(item["balance"])
        age = (as_of_date - posted).days
        totals[_bucket_label(age, edges)] += item["balance"]
        total += item["balance"]
    return PartyCenter(party=party, as_of=as_of, total=total, buckets=totals)
