"""DRAFT (M17.03): sales and use tax reconciliation: collected vs remitted per
jurisdiction and period, with nexus flags for places sold to without a registration.
"""

from __future__ import annotations

from decimal import Decimal


def reconcile(collected_rows: list[dict], remittances: list[dict], registered: set[str]) -> dict:
    """collected_rows: rows from sales_tax.sales_tax_report (estimated_tax per jurisdiction and period).
    remittances: [{jurisdiction, period, amount}]. Balance = collected - remitted."""
    collected: dict[tuple, Decimal] = {}
    for r in collected_rows:
        collected[(r["jurisdiction"], r["period"])] = Decimal(r["estimated_tax"])
    paid: dict[tuple, Decimal] = {}
    for p in remittances:
        k = (p["jurisdiction"], p["period"])
        paid[k] = paid.get(k, Decimal("0")) + Decimal(p["amount"])
    lines = []
    for k in sorted(set(collected) | set(paid)):
        c = collected.get(k, Decimal("0"))
        p = paid.get(k, Decimal("0"))
        lines.append({"jurisdiction": k[0], "period": k[1], "collected": c, "remitted": p, "balance": c - p})
    nexus = sorted({r["jurisdiction"] for r in collected_rows} - set(registered))
    return {"lines": lines, "total_balance": sum((l["balance"] for l in lines), Decimal("0")),
            "nexus_flags": nexus}
