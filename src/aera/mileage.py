"""Vehicle trip classification and business-use percentage. Pure exact-decimal logic."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

PURPOSES = ("business", "personal", "commuting", "other")
CENT = Decimal("0.01")


class MileageError(ValueError):
    pass


@dataclass(frozen=True)
class Trip:
    vehicle_id: str
    trip_date: str
    miles: Decimal
    purpose: str
    odometer_start: int
    odometer_end: int

    def __post_init__(self):
        if not isinstance(self.miles, Decimal) or not self.miles.is_finite() or self.miles < 0:
            raise MileageError("miles must be a non-negative Decimal")
        if self.purpose not in PURPOSES:
            raise MileageError(f"unsupported purpose: {self.purpose!r}")


def business_use_percentage(trips, odometer_total):
    """Business miles / total miles, as a percent rounded to cents.
    Trip miles must sum to the odometer-derived total; no silent adjustment."""
    total_trip_miles = sum((t.miles for t in trips), Decimal("0"))
    if total_trip_miles != Decimal(odometer_total):
        raise MileageError(f"trip miles {total_trip_miles} do not reconcile to odometer total {odometer_total}")
    if total_trip_miles == 0:
        raise MileageError("no miles recorded")
    business = sum((t.miles for t in trips if t.purpose == "business"), Decimal("0"))
    return (business * 100 / total_trip_miles).quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class VehicleYear:
    """A vehicle in one year, with the deduction method already claimed (None until claimed)."""
    vehicle_id: str
    year: int
    method: str = None


@dataclass(frozen=True)
class DeductionClaim:
    vehicle_year: VehicleYear
    method: str
    amount: Decimal


def claim_deduction(vehicle_year, method, business_miles=None, rate=None, rate_source="",
                    total_expenses=None, business_use_pct=None):
    """Claim the mileage OR the actual-expense method for a vehicle-year, never both.
    The mileage rate is an input and must state its source; no rate is built in."""
    if method not in ("mileage", "actual"):
        raise MileageError(f"unknown method {method!r}")
    if vehicle_year.method is not None:
        raise MileageError(
            f"{vehicle_year.vehicle_id} {vehicle_year.year} already uses the {vehicle_year.method} method")
    if method == "mileage":
        if not rate_source:
            raise MileageError("mileage rate requires a stated source (authority and year)")
        if not all(isinstance(v, Decimal) and v.is_finite() and v >= 0 for v in (business_miles, rate)):
            raise MileageError("business_miles and rate must be non-negative finite Decimals")
        amount = (business_miles * rate).quantize(CENT, rounding=ROUND_HALF_UP)
    else:
        if not (isinstance(total_expenses, Decimal) and total_expenses.is_finite() and total_expenses >= 0):
            raise MileageError("total_expenses must be a non-negative finite Decimal")
        if not (isinstance(business_use_pct, Decimal) and Decimal(0) <= business_use_pct <= Decimal(100)):
            raise MileageError("business_use_pct must be between 0 and 100")
        amount = (total_expenses * business_use_pct / 100).quantize(CENT, rounding=ROUND_HALF_UP)
    return DeductionClaim(VehicleYear(vehicle_year.vehicle_id, vehicle_year.year, method), method, amount)


@dataclass(frozen=True)
class OdometerIssue:
    vehicle_id: str
    kind: str      # "gap", "overlap" or "distance_mismatch"
    miles: Decimal
    detail: str


def check_odometer_chain(trips):
    """Per vehicle, trips ordered by odometer must be contiguous; each trip's miles must match its readings."""
    issues = []
    by_vehicle = {}
    for trip in trips:
        by_vehicle.setdefault(trip.vehicle_id, []).append(trip)
        if trip.miles != trip.odometer_end - trip.odometer_start:
            issues.append(OdometerIssue(trip.vehicle_id, "distance_mismatch",
                                        trip.miles - (trip.odometer_end - trip.odometer_start),
                                        f"{trip.trip_date}: miles do not match odometer readings"))
    for vehicle_id, items in by_vehicle.items():
        items.sort(key=lambda x: (x.odometer_start, x.trip_date))
        for previous, current in zip(items, items[1:]):
            difference = current.odometer_start - previous.odometer_end
            if difference > 0:
                issues.append(OdometerIssue(vehicle_id, "gap", Decimal(difference),
                                            f"{previous.trip_date} to {current.trip_date}"))
            elif difference < 0:
                issues.append(OdometerIssue(vehicle_id, "overlap", Decimal(-difference),
                                            f"{previous.trip_date} to {current.trip_date}"))
    return issues
