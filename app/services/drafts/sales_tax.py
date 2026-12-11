"""DRAFT (M17.05 a, M17.03, M17.04): sales-tax report by jurisdiction, month
and assigned sale location, with drill-down to sale ids and explicit flags.

Inputs are plain values. A rule is {jurisdiction, effective_from, effective_to
(None = open), rate}. A sale is {id, date, amount, taxable, location} where
location is the jurisdiction the sale is assigned to (None when missing).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

CENT = Decimal("0.01")


def _q(v: Decimal) -> Decimal:
    return Decimal(v).quantize(CENT, rounding=ROUND_HALF_UP)


def check_rules(rules: list[dict]) -> None:
    """Rules for one jurisdiction must not overlap: history must have one rate per day."""
    by_j = defaultdict(list)
    for r in rules:
        by_j[r["jurisdiction"]].append(r)
    for j, rs in by_j.items():
        rs.sort(key=lambda r: r["effective_from"])
        for a, b in zip(rs, rs[1:]):
            end = a["effective_to"]
            if end is None or end >= b["effective_from"]:
                raise ValueError(f"Overlapping rules for {j}")


def rate_on(rules: list[dict], jurisdiction: str, on: date) -> Decimal | None:
    for r in rules:
        if r["jurisdiction"] != jurisdiction:
            continue
        if r["effective_from"] <= on and (r["effective_to"] is None or on <= r["effective_to"]):
            return Decimal(r["rate"])
    return None


def sales_tax_report(rules: list[dict], sales: list[dict]) -> dict:
    """Returns rows per (jurisdiction, month) and the flags for sales that
    could not be assigned. Every sale lands in exactly one place: a row or a flag."""
    check_rules(rules)
    covered = {r["jurisdiction"] for r in rules}
    rows: dict[tuple, dict] = {}
    flags: list[dict] = []
    for s in sales:
        amount = Decimal(s["amount"])
        loc = s.get("location")
        period = f"{s['date'].year:04d}-{s['date'].month:02d}"
        if loc is None:
            flags.append({"sale_id": s["id"], "amount": amount, "flag": "missing_location"})
            continue
        if loc not in covered:
            flags.append({"sale_id": s["id"], "amount": amount, "flag": "unsupported_jurisdiction"})
            continue
        key = (loc, period)
        row = rows.setdefault(key, {
            "jurisdiction": loc, "period": period, "total_sales": Decimal("0"),
            "taxable_sales": Decimal("0"), "estimated_tax": Decimal("0"),
            "sale_ids": [], "missing_rule_ids": [],
        })
        row["total_sales"] += amount
        row["sale_ids"].append(s["id"])
        if not s.get("taxable", True):
            continue
        rate = rate_on(rules, loc, s["date"])
        if rate is None:
            row["missing_rule_ids"].append(s["id"])
            flags.append({"sale_id": s["id"], "amount": amount, "flag": "missing_rule"})
            continue
        row["taxable_sales"] += amount
        row["estimated_tax"] += amount * rate
    out = []
    for key in sorted(rows):
        r = rows[key]
        r["estimated_tax"] = _q(r["estimated_tax"])
        out.append(r)
    return {"rows": out, "flags": flags}


def reconcile(report: dict, sales: list[dict]) -> Decimal:
    """Total sales in the rows plus flagged sales must equal every sale's amount."""
    in_rows = sum((r["total_sales"] for r in report["rows"]), Decimal("0"))
    flagged = sum((f["amount"] for f in report["flags"] if f["flag"] in ("missing_location", "unsupported_jurisdiction")), Decimal("0"))
    all_sales = sum((Decimal(s["amount"]) for s in sales), Decimal("0"))
    return all_sales - (in_rows + flagged)  # zero when every sale is accounted for


def filing_package(report: dict) -> list[dict]:
    """One line per jurisdiction and month for the filing, with the sale ids to drill to."""
    return [
        {
            "jurisdiction": r["jurisdiction"], "period": r["period"],
            "total_sales": r["total_sales"], "taxable_sales": r["taxable_sales"],
            "estimated_tax": r["estimated_tax"], "sale_ids": list(r["sale_ids"]),
        }
        for r in report["rows"]
    ]
