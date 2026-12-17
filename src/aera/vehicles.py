"""Vehicle and trip records (in memory, JSON-serialisable) and an annual mileage report.

Built on mileage.py. Odometer readings and the mileage rate are caller-supplied; the rate
must carry a stated source. Nothing here is a built-in rate or a tax rule.
"""
from dataclasses import dataclass, field
from decimal import Decimal
import json

from aera.mileage import MileageError, Trip, business_use_percentage, claim_deduction, VehicleYear


@dataclass(frozen=True)
class VehicleRecord:
    vehicle_id: str
    description: str


@dataclass(frozen=True)
class TripRecord:
    trip_id: str
    vehicle_id: str
    trip_date: str
    miles: Decimal
    purpose: str
    odometer_start: int
    odometer_end: int


def _trip_from_dict(item):
    if not isinstance(item.get("miles"), str):
        raise MileageError("trip miles must be an exact decimal string in records")
    try:
        miles = Decimal(item["miles"])
    except Exception as error:
        raise MileageError("invalid trip miles") from error
    return TripRecord(item["trip_id"], item["vehicle_id"], item["trip_date"], miles,
                      item["purpose"], item["odometer_start"], item["odometer_end"])


@dataclass(frozen=True)
class VehicleLog:
    vehicles: tuple = field(default=())
    trips: tuple = field(default=())

    def add_vehicle(self, vehicle_id, description):
        if not vehicle_id or not description:
            raise MileageError("vehicle_id and description are required")
        if any(v.vehicle_id == vehicle_id for v in self.vehicles):
            raise MileageError(f"duplicate vehicle {vehicle_id}")
        return VehicleLog(self.vehicles + (VehicleRecord(vehicle_id, description),), self.trips)

    def add_trip(self, item):
        record = _trip_from_dict(item)
        if any(t.trip_id == record.trip_id for t in self.trips):
            raise MileageError(f"duplicate trip {record.trip_id}")
        if not any(v.vehicle_id == record.vehicle_id for v in self.vehicles):
            raise MileageError(f"unknown vehicle {record.vehicle_id!r}")
        Trip(record.vehicle_id, record.trip_date, record.miles, record.purpose,
             record.odometer_start, record.odometer_end)  # validates purpose and miles
        return VehicleLog(self.vehicles, self.trips + (record,))

    def to_json(self):
        payload = {
            "vehicles": [{"vehicle_id": v.vehicle_id, "description": v.description} for v in self.vehicles],
            "trips": [{"trip_id": t.trip_id, "vehicle_id": t.vehicle_id, "trip_date": t.trip_date,
                       "miles": str(t.miles), "purpose": t.purpose,
                       "odometer_start": t.odometer_start, "odometer_end": t.odometer_end}
                      for t in self.trips],
        }
        return json.dumps(payload, sort_keys=True, indent=2)

    @classmethod
    def from_json(cls, text):
        payload = json.loads(text)
        log = cls()
        for v in payload["vehicles"]:
            log = log.add_vehicle(v["vehicle_id"], v["description"])
        for t in payload["trips"]:
            log = log.add_trip(t)
        return log


def annual_vehicle_report(log, vehicle_id, year, odometer_start, odometer_end, rate, rate_source):
    """Business-use report for one vehicle-year. Trip miles must reconcile exactly to the
    caller-supplied year odometer readings; a mismatch is rejected, never adjusted."""
    if not isinstance(year, int) or isinstance(year, bool):
        raise MileageError("year must be an integer")
    if not any(v.vehicle_id == vehicle_id for v in log.vehicles):
        raise MileageError(f"unknown vehicle {vehicle_id!r}")
    for name, value in (("odometer_start", odometer_start), ("odometer_end", odometer_end)):
        if not isinstance(value, Decimal) or not value.is_finite():
            raise MileageError(f"{name} must be a finite Decimal")
    if odometer_end < odometer_start:
        raise MileageError("odometer_end precedes odometer_start")
    year_trips = [t for t in log.trips if t.vehicle_id == vehicle_id and t.trip_date.startswith(f"{year}-")]
    if not year_trips:
        raise MileageError(f"no trips for {vehicle_id} in {year}")
    trips = [Trip(t.vehicle_id, t.trip_date, t.miles, t.purpose, t.odometer_start, t.odometer_end)
             for t in year_trips]
    pct = business_use_percentage(trips, odometer_end - odometer_start)
    business = sum((t.miles for t in trips if t.purpose == "business"), Decimal("0"))
    claim = claim_deduction(VehicleYear(vehicle_id, year), "mileage", business_miles=business,
                            rate=rate, rate_source=rate_source)
    return {
        "vehicle_id": vehicle_id,
        "year": year,
        "business_miles": business,
        "business_use_pct": pct,
        "mileage_amount": claim.amount,
        "rate": rate,
        "rate_source": rate_source,
        "evidence_trip_ids": tuple(t.trip_id for t in year_trips),
    }
