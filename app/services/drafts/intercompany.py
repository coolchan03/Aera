"""DRAFT (M19.05): reciprocal intercompany balances matched by identity, timing and currency.

Each side posts {pair_id, from_entity, to_entity, amount, currency, date}. A pair matches when
the two sides have the same pair id, the entities are mirror images, the same currency and the
same amount, and the dates are within the agreed timing window (days). Anything else is reported.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal


def match(sides: list[dict], window_days: int = 3) -> dict:
    by_pair: dict[str, list[dict]] = {}
    for s in sides:
        by_pair.setdefault(s["pair_id"], []).append(s)
    matched, problems = [], []
    for pid, group in sorted(by_pair.items()):
        if len(group) != 2:
            problems.append({"pair_id": pid, "problem": "needs exactly two sides"})
            continue
        a, b = group
        if a["currency"] != b["currency"]:
            problems.append({"pair_id": pid, "problem": "currency differs"})
        elif (a["from_entity"], a["to_entity"]) != (b["to_entity"], b["from_entity"]):
            problems.append({"pair_id": pid, "problem": "entities are not mirror images"})
        elif Decimal(a["amount"]) != Decimal(b["amount"]):
            problems.append({"pair_id": pid, "problem": "amounts differ",
                             "difference": Decimal(a["amount"]) - Decimal(b["amount"])})
        elif abs((date.fromisoformat(a["date"]) - date.fromisoformat(b["date"])).days) > window_days:
            problems.append({"pair_id": pid, "problem": "outside the timing window"})
        else:
            matched.append(pid)
    return {"matched": matched, "problems": problems}
