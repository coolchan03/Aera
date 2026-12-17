"""Cash-basis revenue from settlement lineage. Recognition follows the settlement date;
bank clearing dates are carried for reference but never change recognition."""
from dataclasses import dataclass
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
