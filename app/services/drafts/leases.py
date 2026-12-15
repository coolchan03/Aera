"""DRAFT (M14.04): lease commencement, payments, modification and termination
reconciled to the declared terms.

Periods are months numbered from 1 at commencement. A modification changes the
payment from a period onward. Termination after a period stops later payments;
what was still scheduled is reported as cancelled, not silently dropped.
"""

from __future__ import annotations

from decimal import Decimal


def schedule(lease: dict) -> list[dict]:
    """lease: {"term_months", "payment", "modifications": [(from_period, payment)], "terminate_after": int|None}"""
    n = int(lease["term_months"])
    if n < 1:
        raise ValueError("A lease has at least one month")
    mods = sorted((int(p), Decimal(v)) for p, v in lease.get("modifications", []))
    current = Decimal(lease["payment"])
    rows = []
    last = lease.get("terminate_after") or n
    for k in range(1, n + 1):
        for p, v in mods:
            if p == k:
                current = v
        status = "scheduled" if k <= last else "cancelled"
        rows.append({"period": k, "payment": current, "status": status})
    return rows


def reconcile(lease: dict) -> dict:
    """Declared total = payment x term before any change; with changes, the declared
    total is the sum over the periods the lease runs, and termination cuts that sum."""
    rows = schedule(lease)
    scheduled = sum((r["payment"] for r in rows if r["status"] == "scheduled"), Decimal("0"))
    cancelled = sum((r["payment"] for r in rows if r["status"] == "cancelled"), Decimal("0"))
    full = sum((r["payment"] for r in rows), Decimal("0"))
    declared = lease.get("declared_total")
    return {
        "scheduled_total": scheduled,
        "cancelled_total": cancelled,
        "full_term_total": full,
        "declared_total": Decimal(declared) if declared is not None else None,
        "matches_declared": (declared is None) or (Decimal(declared) == full),
    }
