"""DRAFT (M14.01 - M14.03): fixed assets.

Each dimension is a separate record and a separate question:
- acquisition: date paid for it and its cost
- in service: date it is used (depreciation starts here, not at acquisition)
- improvements: dated additions to cost
- business use: a percent in force from a date (dated changes)
- disposal: date and proceeds; gain or loss = proceeds - adjusted basis at disposal

Book depreciation (M14.02) is straight-line by months from the in-service date,
with the cent remainder on the last month. Tax depreciation (M14.03) comes from a
year-keyed table passed in by the caller; a year with no table is refused, never
assumed. Test tables are synthetic.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, ROUND_HALF_UP

CENT = Decimal("0.01")
ALLOWED_CLASSES = ("depreciable", "nondepreciable")


def _q(v: Decimal) -> Decimal:
    return Decimal(v).quantize(CENT, rounding=ROUND_HALF_UP)


def classify(asset: dict) -> dict:
    """M14.02: a depreciable flag needs a life and a reason; nondepreciable needs a reason."""
    cls = asset.get("classification")
    if cls not in ALLOWED_CLASSES:
        raise ValueError("Classification must be depreciable or nondepreciable")
    if not (asset.get("reason") or "").strip():
        raise ValueError("A classification needs a reason")
    if cls == "depreciable" and int(asset.get("life_months") or 0) < 1:
        raise ValueError("A depreciable asset needs a life in months")
    return asset


def basis_on(asset: dict, on: date) -> Decimal:
    """Cost plus improvements dated on or before `on`. Acquisition alone is not enough: not in service yet is still cost."""
    basis = Decimal(asset["cost"])
    for d, amount in asset.get("improvements", []):
        if d <= on:
            basis += Decimal(amount)
    return basis


def business_use_on(asset: dict, on: date) -> Decimal:
    pct = None
    for d, p in sorted(asset.get("business_use", [])):
        if d <= on:
            pct = Decimal(p)
    if pct is None:
        raise ValueError("No business use is recorded for that date")
    return pct


def in_service_on(asset: dict, on: date) -> bool:
    start = asset.get("in_service")
    disposed = (asset.get("disposal") or {}).get("date")
    return start is not None and start <= on and (disposed is None or on < disposed)


def business_basis_on(asset: dict, on: date) -> Decimal:
    return _q(basis_on(asset, on) * business_use_on(asset, on) / 100)


def book_schedule(asset: dict) -> list[dict]:
    """M14.02: straight-line monthly depreciation from in service; cents on the last month."""
    classify(asset)
    if asset["classification"] == "nondepreciable":
        return []
    life = int(asset["life_months"])
    cost = Decimal(asset["cost"])
    cents = int((cost / CENT).to_integral_value(rounding="ROUND_DOWN"))
    base = cents // life
    parts = [base] * life
    parts[-1] += cents - base * life
    start = asset["in_service"]
    out = []
    for i, p in enumerate(parts):
        y, m = divmod(start.month - 1 + i, 12)
        out.append({"month": f"{start.year + (start.month - 1 + i) // 12:04d}-{m + 1:02d}", "amount": Decimal(p) * CENT})
    return out


def reconcile_to_journal(asset: dict, posted: dict[str, Decimal], through: str) -> dict:
    """M14.02: schedule through a month (YYYY-MM) against the depreciation actually posted."""
    sched = [r for r in book_schedule(asset) if r["month"] <= through]
    expected = sum((r["amount"] for r in sched), Decimal("0"))
    booked = sum((Decimal(v) for k, v in posted.items() if k <= through), Decimal("0"))
    return {"expected": expected, "booked": booked, "difference": booked - expected, "matches": booked == expected}


def disposal_gain(asset: dict) -> Decimal:
    """M14.01: proceeds minus the adjusted basis on the disposal date."""
    disp = asset["disposal"]
    return Decimal(disp["proceeds"]) - basis_on(asset, disp["date"])


def tax_depreciation(asset: dict, tax_year: int, tables: dict) -> Decimal:
    """M14.03: a year-keyed table of percentages of basis per tax year index.
    tables[(jurisdiction, tax_year)] = {year_index: percent}. Missing table = refused."""
    key = (asset["jurisdiction"], tax_year)
    if key not in tables:
        raise LookupError(f"No tax schedule for {key[0]} {key[1]}; not assumed")
    index = tax_year - asset["in_service"].year + 1
    pct = Decimal(tables[key].get(index, 0))
    return _q(basis_on(asset, date(tax_year, 12, 31)) * pct / 100)
