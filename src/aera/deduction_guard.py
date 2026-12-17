"""Double-count guard for vehicle deductions and trip purpose classification.

One deduction method per vehicle-year: mileage and actual expenses cannot both be claimed.
Every claim names its source. Amounts are caller-supplied exact Decimals.
"""
from dataclasses import dataclass
from decimal import Decimal

METHODS = ("mileage", "actual")
PURPOSES = ("business", "commuting", "personal", "other")


class DeductionGuardError(ValueError):
    pass


@dataclass(frozen=True)
class Claim:
    vehicle_id: str
    year: int
    method: str
    amount: Decimal
    source: str


@dataclass(frozen=True)
class DeductionLedger:
    claims: tuple = ()

    def claim(self, vehicle_id, year, method, amount, source):
        if method not in METHODS:
            raise DeductionGuardError(f"unknown method {method!r}")
        if not isinstance(amount, Decimal) or not amount.is_finite() or amount < 0:
            raise DeductionGuardError("amount must be a non-negative finite Decimal")
        if not source or not source.strip():
            raise DeductionGuardError("every claim needs a source")
        for existing in self.claims:
            if existing.vehicle_id == vehicle_id and existing.year == year:
                if existing.method != method:
                    raise DeductionGuardError(
                        f"{vehicle_id} {year} already claims {existing.method}; mileage and actual cannot both apply")
                raise DeductionGuardError(f"{vehicle_id} {year} {method} is already claimed")
        return DeductionLedger(self.claims + (Claim(vehicle_id, year, method, amount, source),))


def classify_trips(trips):
    """trips: iterable of (purpose, miles). Every purpose must be known; commuting is never business."""
    totals = {p: Decimal("0") for p in PURPOSES}
    for purpose, miles in trips:
        if purpose not in PURPOSES:
            raise DeductionGuardError(f"unknown trip purpose {purpose!r}")
        if not isinstance(miles, Decimal) or not miles.is_finite() or miles < 0:
            raise DeductionGuardError("miles must be a non-negative finite Decimal")
        totals[purpose] += miles
    return totals
