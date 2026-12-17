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
