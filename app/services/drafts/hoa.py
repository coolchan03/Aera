"""DRAFT (M19.02): HOA assessments, reserves and owner balances.

- Owner balance = assessments charged - payments received (per owner).
- Owner balances in total must equal the assessments receivable account.
- Reserve fund balance = reserve contributions - reserve spending; the operating
  fund never reports reserve money.
"""

from __future__ import annotations

from decimal import Decimal


def owner_balances(charges: list[dict], payments: list[dict]) -> dict[str, Decimal]:
    bal: dict[str, Decimal] = {}
    for c in charges:
        bal[c["owner"]] = bal.get(c["owner"], Decimal("0")) + Decimal(c["amount"])
    for p in payments:
        bal[p["owner"]] = bal.get(p["owner"], Decimal("0")) - Decimal(p["amount"])
    return bal


def reserve_balance(contributions: list[dict], spending: list[dict]) -> Decimal:
    fund = [c for c in contributions if c["fund"] == "reserve"]
    spent = [s for s in spending if s["fund"] == "reserve"]
    return sum((Decimal(c["amount"]) for c in fund), Decimal("0")) - sum((Decimal(s["amount"]) for s in spent), Decimal("0"))


def reconcile_receivable(balances: dict[str, Decimal], assessments_receivable_gl) -> dict:
    total = sum(balances.values(), Decimal("0"))
    diff = Decimal(assessments_receivable_gl) - total
    return {"owner_total": total, "gl": Decimal(assessments_receivable_gl), "difference": diff, "matches": diff == 0}
