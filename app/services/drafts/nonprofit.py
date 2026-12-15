"""DRAFT (M19.03): nonprofit restrictions, funds and donor reports.

- Net assets are split by restriction: without donor restriction, with donor restriction.
- A release moves money from with-restriction to without-restriction only when its
  condition is met (a dated condition met on or before the release date).
- The donor report totals each donor's gifts and must equal the contributions in the books.
"""

from __future__ import annotations

from decimal import Decimal


def net_assets(gifts: list[dict], releases: list[dict], as_of: str) -> dict:
    """gifts: {donor, amount, restriction: "none"|"purpose"|"time", date}
    releases: {amount, condition_met_on, date}. A release counts only if its condition was met by its date."""
    restricted = sum((Decimal(g["amount"]) for g in gifts if g["restriction"] != "none" and g["date"] <= as_of), Decimal("0"))
    unrestricted = sum((Decimal(g["amount"]) for g in gifts if g["restriction"] == "none" and g["date"] <= as_of), Decimal("0"))
    for r in releases:
        if r["date"] > as_of:
            continue
        if r["condition_met_on"] is None or r["condition_met_on"] > r["date"]:
            raise ValueError("A release before its condition is met is refused")
        restricted -= Decimal(r["amount"])
        unrestricted += Decimal(r["amount"])
    return {"without_restriction": unrestricted, "with_restriction": restricted,
            "total": unrestricted + restricted}


def donor_report(gifts: list[dict]) -> dict[str, Decimal]:
    out: dict[str, Decimal] = {}
    for g in gifts:
        out[g["donor"]] = out.get(g["donor"], Decimal("0")) + Decimal(g["amount"])
    return out


def reconcile_donors(gifts: list[dict], contributions_gl) -> dict:
    total = sum((Decimal(g["amount"]) for g in gifts), Decimal("0"))
    diff = Decimal(contributions_gl) - total
    return {"report_total": total, "gl": Decimal(contributions_gl), "difference": diff, "matches": diff == 0}
