"""Overhead allocation by driver (M11.05), rough draft.

allocate(pool, drivers) splits a pool across buckets in proportion to driver
quantities, in whole cents, so the allocated amounts add back to the pool
exactly (largest-remainder rounding). Not yet: versioned drivers, review
sign-off, and per-hour / item / job / customer reconciliation to the ledger.
"""

from decimal import Decimal, ROUND_DOWN

CENT = Decimal("0.01")


def allocate(pool, drivers: dict) -> dict:
    """{bucket: Decimal amount}. `drivers` maps bucket -> non-negative quantity.
    Raises ValueError for no drivers, negative quantities, or a zero driver total
    when the pool is non-zero."""
    pool = Decimal(str(pool)).quantize(CENT)
    if not drivers:
        raise ValueError("at least one driver is required")
    qty = {k: Decimal(str(v)) for k, v in drivers.items()}
    if any(v < 0 for v in qty.values()):
        raise ValueError("driver quantities cannot be negative")
    total = sum(qty.values())
    if total == 0:
        if pool == 0:
            return {k: Decimal("0.00") for k in qty}
        raise ValueError("drivers total zero; nothing to allocate the pool across")

    cents = pool / CENT
    raw = {k: cents * v / total for k, v in qty.items()}
    floor = {k: raw[k].to_integral_value(rounding=ROUND_DOWN) for k in raw}
    short = int(cents - sum(floor.values()))
    # give the leftover cents to the largest fractional remainders (ties by name)
    order = sorted(raw, key=lambda k: (-(raw[k] - floor[k]), str(k)))
    for k in order[:short]:
        floor[k] += 1
    return {k: (floor[k] * CENT).quantize(CENT) for k in floor}
