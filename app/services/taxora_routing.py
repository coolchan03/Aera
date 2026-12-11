# DRAFT (M20.06): route approved Taxora adjustments.
# Financial-book adjustments post through the ledger only after local approval.
# Tax-only adjustments never reach the ledger; they go to a separate overlay list.

from __future__ import annotations

from decimal import Decimal, InvalidOperation

LEDGER = "ledger"
OVERLAY = "tax_overlay"


class RoutingError(Exception):
    pass


def route_adjustment(adjustment: dict) -> dict:
    kind = adjustment.get("kind")
    if kind == "tax_only":
        return {"route": OVERLAY, "adjustment": adjustment}
    if kind != "financial_book":
        raise RoutingError(f"unknown adjustment kind: {kind!r}")
    if not adjustment.get("approved_by"):
        raise RoutingError("financial-book adjustment has no local approval")
    lines = adjustment.get("lines") or []
    total = Decimal("0")
    for line in lines:
        try:
            total += Decimal(str(line["amount"]))
        except (KeyError, InvalidOperation) as exc:
            raise RoutingError("line amount is not an exact decimal") from exc
    if total != 0:
        raise RoutingError(f"entry does not balance: {total}")
    return {"route": LEDGER, "lines": lines}
