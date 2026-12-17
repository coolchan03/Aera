"""Cash-basis revenue from settlement lineage. Recognition follows the settlement date;
bank clearing dates are carried for reference but never change recognition."""
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

KINDS = ("payment", "refund")


class CashBasisError(ValueError):
    pass


@dataclass(frozen=True)
class SettlementEvent:
    event_id: str
    invoice_id: str
    kind: str
    date: str  # settlement date, ISO
    amount: Decimal
    cleared_date: str = None  # reference only

    def __post_init__(self):
        if self.kind not in KINDS:
            raise CashBasisError(f"unsupported settlement kind {self.kind!r}; credits/fees/prepayments need explicit rules")
        if not isinstance(self.amount, Decimal) or not self.amount.is_finite() or self.amount <= 0:
            raise CashBasisError("amount must be a positive finite Decimal")


@dataclass(frozen=True)
class CashRevenue:
    amount: Decimal
    event_ids: tuple


def cash_basis_revenue(events, start, end):
    total, ids = Decimal("0"), []
    for e in events:
        if start <= e.date <= end:
            total += e.amount if e.kind == "payment" else -e.amount
            ids.append(e.event_id)
    return CashRevenue(total, tuple(ids))


def _require_decimal_expense(value):
    if type(value) is not Decimal:
        raise TypeError("Amounts must be Decimal, not %s" % type(value).__name__)


def _paid_through_expense(bill, payments, cutoff):
    paid = sum((p["amount"] for p in payments
                if p["bill_id"] == bill["id"] and p["paid_on"] <= cutoff), Decimal("0"))
    return min(paid, bill["amount"])


def cash_basis_expense(bills, payments, period_start, period_end):
    by_id = {b["id"]: b for b in bills}
    for bill in bills:
        _require_decimal_expense(bill["amount"])
    for payment in payments:
        _require_decimal_expense(payment["amount"])
        if payment["bill_id"] not in by_id:
            raise ValueError(f"Payment references unknown bill {payment['bill_id']!r}")
    day_before = (date.fromisoformat(period_start) - timedelta(days=1)).isoformat()
    result = {}
    for bill in bills:
        recognized = (_paid_through_expense(bill, payments, period_end)
                      - _paid_through_expense(bill, payments, day_before))
        if recognized:
            result[bill["account"]] = result.get(bill["account"], Decimal("0")) + recognized
    return result
