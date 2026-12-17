"""Bank reconciliation checks. Pure exact-decimal logic; never forces a balance."""
from dataclasses import dataclass
from decimal import Decimal


class ReconciliationError(ValueError):
    pass


@dataclass(frozen=True)
class Item:
    item_id: str
    amount: Decimal


@dataclass(frozen=True)
class Result:
    balanced: bool
    difference: Decimal  # ending - (beginning + cleared); zero only when it ties


@dataclass(frozen=True)
class Discrepancy:
    item_id: str
    kind: str  # "changed", "removed" or "late"


def _dec(value, name):
    if isinstance(value, bool) or not isinstance(value, (str, Decimal)):
        raise ReconciliationError(f"{name} must be a decimal string or Decimal")
    number = Decimal(value)
    if not number.is_finite():
        raise ReconciliationError(f"{name} must be finite")
    return number


def reconcile(beginning, ending, cleared):
    begin, end = _dec(beginning, "beginning"), _dec(ending, "ending")
    difference = end - (begin + sum((i.amount for i in cleared), Decimal("0")))
    return Result(difference == 0, difference)


def find_discrepancies(reconciled, current):
    """Compare items present at reconciliation time with the ledger now."""
    before = {i.item_id: i.amount for i in reconciled}
    after = {i.item_id: i.amount for i in current}
    found = []
    for item_id, amount in before.items():
        if item_id not in after:
            found.append(Discrepancy(item_id, "removed"))
        elif after[item_id] != amount:
            found.append(Discrepancy(item_id, "changed"))
    for item_id in after:
        if item_id not in before:
            found.append(Discrepancy(item_id, "late"))
    return found
