# DRAFT (M08.02 refunds, deposits, merchant fees): lineage of customer money.
# A deposit is unapplied until allocated. A refund reduces the unapplied balance and keeps
# its source. A processor payout gross = net + fee, with each piece linked to the payment.

from __future__ import annotations

from decimal import Decimal

ZERO = Decimal("0")


class Lineage:
    def __init__(self):
        self.events: list[dict] = []
        self.unapplied = ZERO

    def deposit(self, ref: str, amount: str) -> None:
        self.unapplied += Decimal(amount)
        self.events.append({"type": "deposit", "ref": ref, "amount": amount})

    def refund(self, ref: str, amount: str, source_ref: str) -> None:
        amt = Decimal(amount)
        if amt > self.unapplied:
            raise ValueError("refund exceeds unapplied balance")
        self.unapplied -= amt
        self.events.append({"type": "refund", "ref": ref, "amount": amount, "source": source_ref})

    def payout(self, ref: str, gross: str, fee: str) -> dict:
        g, f = Decimal(gross), Decimal(fee)
        net = g - f
        self.events.append({"type": "payout", "ref": ref, "gross": gross, "fee": fee, "net": str(net)})
        return {"net": str(net), "fee": fee, "gross": gross}
