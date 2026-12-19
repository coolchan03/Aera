"""Saved vehicles and mileage trips (records group "vehicles").

The group holds {"vehicles": [...], "trips": [...]} and is validated on every load; damaged
data is refused. Vehicles have a name, a description and an active flag. Trips have a date,
a purpose (business, personal, commuting, other), miles, a description and optional odometer
readings. When both odometer readings are given, the end must be after the start and the
odometer distance must agree with the trip miles within 0.5 (readings are whole numbers, miles
may have up to two decimal places).

A mileage deduction is never built in. The user types the rate and its source text; without a
rate no deduction is shown (the summary says why), and a rate without a source is refused.
Deduction arithmetic uses aera.mileage.claim_deduction. Records only: nothing here posts to
the ledger.
"""
import re
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from uuid import uuid4

from aera.company_records import load_state, update_group
from aera.mileage import PURPOSES, MileageError, VehicleYear, claim_deduction

GROUP = "vehicles"
CENT = Decimal("0.01")
ODOMETER_TOLERANCE = Decimal("0.5")
_MAX_MILES = Decimal("100000")


class VehicleStoreError(ValueError):
    """Refused with a reason. Nothing was written when this is raised."""


# --- validation helpers ----------------------------------------------------

def _text(value, label, limit, *, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise VehicleStoreError(f"{label} must be text.")
    clean = value.strip()
    if required and not clean:
        raise VehicleStoreError(f"{label} is required.")
    if len(clean) > limit:
        raise VehicleStoreError(f"{label} must be at most {limit} characters.")
    return clean


def _decimal(value, label, places):
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise VehicleStoreError(f"{label} must be a number.")
    try:
        number = Decimal(str(value).strip())
    except InvalidOperation:
        raise VehicleStoreError(f"{label} must be a number.") from None
    if not number.is_finite():
        raise VehicleStoreError(f"{label} must be finite.")
    if number.as_tuple().exponent < -places:
        raise VehicleStoreError(f"{label} can have at most {places} decimal places.")
    return number


def _miles(value, label="Miles"):
    number = _decimal(value, label, 2)
    if number <= 0:
        raise VehicleStoreError(f"{label} must be more than zero.")
    if number > _MAX_MILES:
        raise VehicleStoreError(f"{label} cannot be more than {_MAX_MILES}.")
    return number


def _iso_date(value, label="Date"):
    if not isinstance(value, str) or not value.strip():
        raise VehicleStoreError(f"{label} must be an ISO date (YYYY-MM-DD).")
    try:
        return date.fromisoformat(value.strip()).isoformat()
    except ValueError:
        raise VehicleStoreError(f"{label} must be an ISO date (YYYY-MM-DD).") from None


def _year(value):
    if isinstance(value, bool) or not isinstance(value, int) or not 1900 <= value <= 2100:
        raise VehicleStoreError("Year must be a four-digit whole number from 1900 to 2100.")
    return value


def _odometer(value, label):
    """Normalise an optional whole-number odometer reading to text ("" when blank)."""
    if value is None:
        return ""
    if isinstance(value, bool):
        raise VehicleStoreError(f"{label} must be a whole number.")
    if isinstance(value, int):
        number = value
    elif isinstance(value, str):
        clean = value.strip()
        if not clean:
            return ""
        if not re.fullmatch(r"\d{1,12}", clean):
            raise VehicleStoreError(f"{label} must be a whole number.")
        number = int(clean)
    else:
        raise VehicleStoreError(f"{label} must be a whole number.")
    if number < 0:
        raise VehicleStoreError(f"{label} cannot be negative.")
    return str(number)


def _money_text(value):
    rounded = Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)
    if rounded == 0:
        rounded = Decimal("0.00")
    return f"{rounded:.2f}"


def _miles_text(value):
    number = Decimal(value)
    if number == 0:
        return "0"
    return format(number.normalize(), "f")


def _vehicle_record(raw):
    fields = {"vehicle_id", "name", "description", "active"}
    if not isinstance(raw, dict) or set(raw) != fields:
        raise VehicleStoreError("A saved vehicle is incomplete or has unknown fields.")
    vehicle_id = raw["vehicle_id"]
    if not isinstance(vehicle_id, str) or not vehicle_id.strip() or len(vehicle_id) > 128:
        raise VehicleStoreError("A saved vehicle has an invalid id.")
    if type(raw["active"]) is not bool:
        raise VehicleStoreError("A saved vehicle has a damaged active flag.")
    return {"vehicle_id": vehicle_id.strip(), "name": _text(raw["name"], "Vehicle name", 120, required=True),
            "description": _text(raw["description"], "Description", 300), "active": raw["active"]}


def _trip_record(raw, vehicles_by_id):
    fields = {"trip_id", "vehicle_id", "date", "purpose", "miles", "description", "odometer_start",
              "odometer_end"}
    if not isinstance(raw, dict) or set(raw) != fields:
        raise VehicleStoreError("A saved trip is incomplete or has unknown fields.")
    trip_id = raw["trip_id"]
    if not isinstance(trip_id, str) or not trip_id.strip() or len(trip_id) > 128:
        raise VehicleStoreError("A saved trip has an invalid id.")
    vehicle_id = raw["vehicle_id"]
    if not isinstance(vehicle_id, str) or vehicle_id not in vehicles_by_id:
        raise VehicleStoreError("A saved trip names a vehicle that does not exist.")
    if raw["purpose"] not in PURPOSES:
        raise VehicleStoreError("A saved trip has an unknown purpose.")
    day = _iso_date(raw["date"], "Trip date")
    miles = _miles(raw["miles"], "Miles")
    description = _text(raw["description"], "Description", 200, required=True)
    start = _odometer(raw["odometer_start"], "Odometer start")
    end = _odometer(raw["odometer_end"], "Odometer end")
    if start and end:
        if int(end) <= int(start):
            raise VehicleStoreError("Odometer end must be after odometer start.")
        if abs(Decimal(int(end) - int(start)) - miles) > ODOMETER_TOLERANCE:
            raise VehicleStoreError("Trip miles do not agree with the odometer readings.")
    return {"trip_id": trip_id.strip(), "vehicle_id": vehicle_id, "date": day, "purpose": raw["purpose"],
            "miles": _miles_text(miles), "description": description, "odometer_start": start,
            "odometer_end": end}


def _validated(raw):
    if not isinstance(raw, dict) or set(raw) != {"vehicles", "trips"}:
        raise VehicleStoreError("Saved vehicles data has an unexpected shape.")
    if not isinstance(raw["vehicles"], list) or not isinstance(raw["trips"], list):
        raise VehicleStoreError("Saved vehicles data has an unexpected shape.")
    vehicles = []
    seen = set()
    for item in raw["vehicles"]:
        record = _vehicle_record(item)
        if record["vehicle_id"] in seen:
            raise VehicleStoreError("A vehicle id is saved twice.")
        seen.add(record["vehicle_id"])
        vehicles.append(record)
    by_id = {v["vehicle_id"]: v for v in vehicles}
    trips = []
    trip_ids = set()
    for item in raw["trips"]:
        record = _trip_record(item, by_id)
        if record["trip_id"] in trip_ids:
            raise VehicleStoreError("A trip id is saved twice.")
        trip_ids.add(record["trip_id"])
        trips.append(record)
    return {"vehicles": vehicles, "trips": trips}


def _empty():
    return {"vehicles": [], "trips": []}


def _load(store):
    return _validated(load_state(store).get(GROUP, _empty()))


# --- vehicles --------------------------------------------------------------

def list_vehicles(store):
    """Saved vehicles in saved order."""
    return [dict(v) for v in _load(store)["vehicles"]]


def save_vehicle(store, fields, vehicle_id=None):
    """Create a vehicle, or edit one by id. Returns the saved vehicle."""
    if not isinstance(fields, dict):
        raise VehicleStoreError("Vehicle fields must be a mapping.")
    unknown = set(fields) - {"name", "description", "active"}
    if unknown:
        raise VehicleStoreError(f"Unknown vehicle field {sorted(unknown)[0]!r}.")
    clean = {"vehicle_id": vehicle_id or uuid4().hex,
             "name": _text(fields.get("name", ""), "Vehicle name", 120, required=True),
             "description": _text(fields.get("description", ""), "Description", 300),
             "active": fields.get("active", True)}
    if type(clean["active"]) is not bool:
        raise VehicleStoreError("Active must be true or false.")

    def mutate(raw):
        data = _validated(raw)
        if vehicle_id is None:
            if clean["vehicle_id"] in {v["vehicle_id"] for v in data["vehicles"]}:
                raise VehicleStoreError("That vehicle id already exists.")
            data["vehicles"].append(clean)
        else:
            index = next((i for i, v in enumerate(data["vehicles"]) if v["vehicle_id"] == vehicle_id), None)
            if index is None:
                raise VehicleStoreError("That vehicle does not exist.")
            data["vehicles"][index] = clean
        return data, dict(clean)

    return update_group(store, GROUP, _empty, mutate)


def delete_vehicle(store, vehicle_id):
    """Remove a vehicle that has no trips. Returns the removed vehicle."""
    def mutate(raw):
        data = _validated(raw)
        found = next((v for v in data["vehicles"] if v["vehicle_id"] == vehicle_id), None)
        if found is None:
            raise VehicleStoreError("That vehicle does not exist.")
        if any(t["vehicle_id"] == vehicle_id for t in data["trips"]):
            raise VehicleStoreError("A vehicle with trips cannot be deleted.")
        data["vehicles"] = [v for v in data["vehicles"] if v["vehicle_id"] != vehicle_id]
        return data, dict(found)

    return update_group(store, GROUP, _empty, mutate)


# --- trips -----------------------------------------------------------------

def _view_trip(raw):
    view = dict(raw)
    view["miles"] = Decimal(raw["miles"])
    return view


def list_trips(store, vehicle_id=None, year=None):
    """Saved trips in saved order, optionally filtered by vehicle and/or year. Miles are Decimals."""
    data = _load(store)
    out = []
    for item in data["trips"]:
        if vehicle_id is not None and item["vehicle_id"] != vehicle_id:
            continue
        if year is not None:
            _year(year)
            if not item["date"].startswith(f"{year}-"):
                continue
        out.append(_view_trip(item))
    return out


def add_trip(store, fields):
    """Validate and save one trip. Returns the saved trip (miles as Decimal)."""
    if not isinstance(fields, dict):
        raise VehicleStoreError("Trip fields must be a mapping.")
    allowed = {"vehicle_id", "date", "purpose", "miles", "description", "odometer_start", "odometer_end"}
    unknown = set(fields) - allowed
    if unknown:
        raise VehicleStoreError(f"Unknown trip field {sorted(unknown)[0]!r}.")

    def mutate(raw):
        data = _validated(raw)
        by_id = {v["vehicle_id"]: v for v in data["vehicles"]}
        record = _trip_record({"trip_id": uuid4().hex, "vehicle_id": fields.get("vehicle_id", ""),
                               "date": fields.get("date", ""), "purpose": fields.get("purpose", ""),
                               "miles": fields.get("miles", ""), "description": fields.get("description", ""),
                               "odometer_start": fields.get("odometer_start", ""),
                               "odometer_end": fields.get("odometer_end", "")}, by_id)
        data["trips"].append(record)
        return data, _view_trip(record)

    return update_group(store, GROUP, _empty, mutate)


def delete_trip(store, trip_id):
    """Remove one trip by id. Returns the removed trip (miles as Decimal)."""
    def mutate(raw):
        data = _validated(raw)
        found = next((t for t in data["trips"] if t["trip_id"] == trip_id), None)
        if found is None:
            raise VehicleStoreError("That trip does not exist.")
        data["trips"] = [t for t in data["trips"] if t["trip_id"] != trip_id]
        return data, _view_trip(found)

    return update_group(store, GROUP, _empty, mutate)


# --- reporting -------------------------------------------------------------

def _filter(trips, vehicle_id=None, year=None):
    out = []
    for trip in trips:
        if vehicle_id is not None and trip["vehicle_id"] != vehicle_id:
            continue
        if year is not None and not trip["date"].startswith(f"{year}-"):
            continue
        out.append(trip)
    return out


def trip_totals(trips, vehicle_id=None, year=None):
    """Miles by purpose and in total, as exact Decimals, for the filtered trips."""
    if year is not None:
        _year(year)
    totals = {purpose: Decimal("0") for purpose in PURPOSES}
    totals["total"] = Decimal("0")
    for trip in _filter(trips, vehicle_id, year):
        miles = trip["miles"] if isinstance(trip["miles"], Decimal) else Decimal(str(trip["miles"]))
        if trip["purpose"] not in PURPOSES:
            raise VehicleStoreError(f"Unsupported trip purpose {trip['purpose']!r}.")
        totals[trip["purpose"]] += miles
        totals["total"] += miles
    return totals


def business_use_percent(trips, vehicle_id, year):
    """Business miles as a percent of all miles for one vehicle-year, rounded to cents, or None without miles."""
    totals = trip_totals(trips, vehicle_id, year)
    if totals["total"] == 0:
        return None
    return (totals["business"] * 100 / totals["total"]).quantize(CENT, rounding=ROUND_HALF_UP)


def year_summary(store, vehicle_id, year, rate=None, rate_source=""):
    """Business-use summary for one vehicle and year.

    rate and rate_source are caller input. Without a rate no deduction is shown and
    deduction_reason explains why; a rate without a non-empty source is refused. Returns:
    {vehicle_id, vehicle_name, year, totals, business_use_percent, rate, rate_source,
     deduction (Decimal cents text or None), deduction_reason}.
    """
    if not isinstance(vehicle_id, str) or not vehicle_id.strip():
        raise VehicleStoreError("Choose a vehicle first.")
    year = _year(year)
    data = _load(store)
    vehicle = next((v for v in data["vehicles"] if v["vehicle_id"] == vehicle_id), None)
    if vehicle is None:
        raise VehicleStoreError("That vehicle does not exist.")
    trips = [_view_trip(t) for t in _filter(data["trips"], vehicle_id, year)]
    totals = trip_totals(trips, vehicle_id, year)
    percent = business_use_percent(trips, vehicle_id, year)
    source = _text(rate_source, "Rate source", 200)
    deduction = None
    reason = ""
    clean_rate = None
    if rate is None or (isinstance(rate, str) and not rate.strip()):
        reason = "No rate was given, so no deduction is shown."
    else:
        clean_rate = _decimal(rate, "Rate", 4)
        if clean_rate < 0:
            raise VehicleStoreError("Rate cannot be negative.")
        if clean_rate > Decimal("10"):
            raise VehicleStoreError("Rate cannot be more than 10 per mile.")
        if not source:
            raise VehicleStoreError("A mileage rate needs its source (authority and year).")
        try:
            claim = claim_deduction(VehicleYear(vehicle_id, year), "mileage",
                                    business_miles=totals["business"], rate=clean_rate, rate_source=source)
        except MileageError as error:
            raise VehicleStoreError(str(error)) from None
        deduction = claim.amount
    return {"vehicle_id": vehicle_id, "vehicle_name": vehicle["name"], "year": year, "totals": totals,
            "business_use_percent": percent, "rate": clean_rate, "rate_source": source,
            "deduction": _money_text(deduction) if deduction is not None else None,
            "deduction_reason": reason}
