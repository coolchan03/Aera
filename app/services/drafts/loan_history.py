"""DRAFT (M13.04): revised loan terms keep the historical schedule.

A history is a list of revisions. Revision 1 is the original terms from period 1.
A later revision starts at from_period: periods before it are copied unchanged
from the earlier schedule (never recomputed), and the schedule from from_period
is re-amortized from the balance that stood at the end of the period before.
Each revision's full schedule stays in the history.
"""

from __future__ import annotations

from decimal import Decimal

from app.services.drafts import loans


def build(history: list[dict]) -> list[dict]:
    """history: [{"from_period": 1, "n": total_periods, "rate_changes": [(period, rate)], "kind": "compound"}, ...]
    Returns [{"revision": i, "from_period": f, "rows": [...]}] for every revision in order."""
    if not history or history[0]["from_period"] != 1:
        raise ValueError("The first revision starts at period 1")
    out = []
    principal = None
    prev_rows: list[dict] = []
    for i, rev in enumerate(history, 1):
        if i == 1:
            principal = Decimal(rev["principal"])
            rows = loans.schedule(principal, rev["n"], rev["rate_changes"], rev.get("kind", "compound"))
        else:
            start = rev["from_period"]
            if start <= 1 or start > len(prev_rows) + 1:
                raise ValueError("A revision starts inside the schedule it revises")
            kept = [dict(r) for r in prev_rows if r["period"] < start]
            opening = kept[-1]["closing"] if kept else principal
            remaining = rev["n"] - start + 1
            shifted = [(p - start + 1, Decimal(r)) for p, r in rev["rate_changes"] if p >= start]
            if not shifted or shifted[0][0] != 1:
                # carry the rate in force at the revision point
                current = prev_rows[start - 1]["annual_rate"]
                shifted = [(1, current)] + shifted
            tail = loans.schedule(opening, remaining, shifted, rev.get("kind", "compound"))
            for r in tail:
                r["period"] += start - 1
            rows = kept + tail
        out.append({"revision": i, "from_period": 1 if i == 1 else rev["from_period"], "rows": rows})
        prev_rows = rows
    return out
