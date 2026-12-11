# DRAFT (M17.03, M17.05): sales and use tax by jurisdiction.
# Rates are supplied as data per location (state, county, city, special components).
# Tax is never guessed: a sale with no location, a location with no rate table, or an
# exemption without an approved receipt is flagged, not taxed.
# Nexus: a sale into a state with no registration is flagged, not filed.

from __future__ import annotations

from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")
ZERO = Decimal("0")


def _money(x: Decimal) -> Decimal:
    return x.quantize(CENT, rounding=ROUND_HALF_UP)


def tax_for_sale(sale: dict, locations: dict[str, dict], registered_states: set[str],
                 approved_receipts: set[str]) -> dict:
    flags: list[str] = []
    amount = Decimal(sale["taxable_amount"])
    loc_id = sale.get("location_id")
    loc = locations.get(loc_id) if loc_id else None
    if loc is None:
        flags.append("missing_location")
        return {"sale_id": sale["id"], "jurisdiction": None, "taxable": _money(amount),
                "tax": ZERO, "flags": flags}
    if loc["state"] not in registered_states:
        flags.append("no_nexus_registration")
    if loc.get("rate_table") is None:
        flags.append("unsupported_location_rules")
    exemption = sale.get("exemption_receipt_id")
    if exemption and exemption not in approved_receipts:
        flags.append("exemption_receipt_not_approved")
        exemption = None
    if exemption or not loc.get("rate_table"):
        tax = ZERO
    else:
        rate = sum(Decimal(r) for r in loc["rate_table"].values())
        tax = _money(amount * rate)
    return {"sale_id": sale["id"], "jurisdiction": loc["jurisdiction"], "taxable": _money(amount),
            "tax": tax, "flags": sorted(flags)}


def filing_packages(rows: list[dict]) -> dict:
    """Group clean rows by (jurisdiction, period). Flagged rows are kept out of totals."""
    packages: dict[tuple, dict] = defaultdict(lambda: {"taxable": ZERO, "tax": ZERO, "sales": 0})
    held: list[dict] = []
    for r in rows:
        if r["flags"]:
            held.append(r)
            continue
        key = (r["jurisdiction"], r["period"])
        p = packages[key]
        p["taxable"] += r["taxable"]
        p["tax"] += r["tax"]
        p["sales"] += 1
    out = {f"{j}|{p}": {"jurisdiction": j, "period": p, "taxable": str(v["taxable"]),
                        "tax": str(v["tax"]), "sales": v["sales"]}
           for (j, p), v in sorted(packages.items())}
    return {"packages": out, "held": held,
            "total_tax": str(sum((v["tax"] for v in packages.values()), ZERO))}
