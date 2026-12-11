"""DRAFT (M19.06): consolidation with approved eliminations, reversible, without altering
the constituent books.

- consolidated = sum of constituent balances, then approved eliminations applied on top.
- An elimination needs an approver and must reference a matched intercompany pair.
- Eliminations are kept as entries; reversing one removes it from the consolidation only.
- Constituent balances are never written to: consolidate() works on copies.
"""

from __future__ import annotations

import copy
from decimal import Decimal


def consolidate(constituents: dict[str, dict[str, Decimal]], eliminations: list[dict]) -> dict:
    """eliminations: {id, account, amount, approved_by, pair_id, reversed: bool}"""
    before = copy.deepcopy(constituents)
    total: dict[str, Decimal] = {}
    for entity, balances in constituents.items():
        for acct, amt in balances.items():
            total[acct] = total.get(acct, Decimal("0")) + Decimal(amt)
    applied = []
    for e in eliminations:
        if e.get("reversed"):
            continue
        if not (e.get("approved_by") or "").strip():
            raise ValueError("An elimination needs an approver")
        if not e.get("pair_id"):
            raise ValueError("An elimination references a matched intercompany pair")
        total[e["account"]] = total.get(e["account"], Decimal("0")) - Decimal(e["amount"])
        applied.append(e["id"])
    if constituents != before:
        raise RuntimeError("Constituent books were altered")
    return {"consolidated": total, "applied": applied}
