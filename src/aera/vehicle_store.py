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
import csv
import io
import re
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from uuid import uuid4

from aera.company_records import load_state, update_group
from aera.mileage import (PURPOSES, MileageError, Trip, VehicleYear, check_odometer_chain,
                          claim_deduction)

GROUP = "vehicles"
CENT = Decimal("0.01")
ODOMETER_TOLERANCE = Decimal("0.5")
_MAX_MILES = Decimal("100000")
EXPENSE_CATEGORIES = ("fuel", "repairs", "insurance", "registration", "interest", "parking",
                      "tolls", "depreciation", "other")
METHODS = ("mileage", "actual")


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


def _expense_record(raw, vehicles_by_id):
    fields = {"expense_id", "vehicle_id", "date", "category", "amount", "description", "source"}
    if not isinstance(raw, dict) or set(raw) != fields:
        raise VehicleStoreError("A saved vehicle expense is incomplete or has unknown fields.")
    expense_id = raw["expense_id"]
    if not isinstance(expense_id, str) or not expense_id.strip() or len(expense_id) > 128:
        raise VehicleStoreError("A saved vehicle expense has an invalid id.")
    vehicle_id = raw["vehicle_id"]
    if not isinstance(vehicle_id, str) or vehicle_id not in vehicles_by_id:
        raise VehicleStoreError("A saved vehicle expense names a vehicle that does not exist.")
    if raw["category"] not in EXPENSE_CATEGORIES:
        raise VehicleStoreError("A saved vehicle expense has an unknown category.")
    amount = _decimal(raw["amount"], "Expense amount", 2)
    if amount <= 0:
        raise VehicleStoreError("Expense amount must be more than zero.")
    return {"expense_id": expense_id.strip(), "vehicle_id": vehicle_id,
            "date": _iso_date(raw["date"], "Expense date"), "category": raw["category"],
            "amount": _money_text(amount),
            "description": _text(raw["description"], "Expense description", 200, required=True),
            "source": _text(raw["source"], "Expense source", 300, required=True)}


def _claim_record(raw, vehicles_by_id, trip_ids):
    fields = {"vehicle_id", "year", "method", "amount", "rate", "rate_source", "business_miles",
              "business_use_percent", "expense_total", "evidence_trip_ids", "odometer_start",
              "odometer_end", "claimed_at", "source"}
    if not isinstance(raw, dict) or set(raw) != fields:
        raise VehicleStoreError("A saved vehicle claim is incomplete or has unknown fields.")
    vehicle_id = raw["vehicle_id"]
    if not isinstance(vehicle_id, str) or vehicle_id not in vehicles_by_id:
        raise VehicleStoreError("A saved vehicle claim names a vehicle that does not exist.")
    if raw["method"] not in METHODS:
        raise VehicleStoreError("A saved vehicle claim has an unknown method.")
    year = _year(raw["year"])
    amount = _decimal(raw["amount"], "Claim amount", 2)
    if amount < 0:
        raise VehicleStoreError("Claim amount cannot be negative.")
    rate_text = raw["rate"]
    if not isinstance(rate_text, str):
        raise VehicleStoreError("A saved vehicle claim rate must be text.")
    if rate_text:
        rate = _decimal(rate_text, "Claim rate", 4)
        if rate < 0 or rate > Decimal("10"):
            raise VehicleStoreError("Claim rate is outside the supported range.")
        rate_text = format(rate.normalize(), "f")
    rate_source = _text(raw["rate_source"], "Claim rate source", 200)
    if raw["method"] == "mileage" and not rate_source:
        raise VehicleStoreError("A mileage claim needs its rate source.")
    business_miles = _decimal(raw["business_miles"], "Business miles", 2)
    if business_miles < 0:
        raise VehicleStoreError("Business miles cannot be negative.")
    pct_text = raw["business_use_percent"]
    if not isinstance(pct_text, str):
        raise VehicleStoreError("A saved business use percent must be text.")
    if pct_text:
        pct = _decimal(pct_text, "Business use percent", 2)
        if pct < 0 or pct > 100:
            raise VehicleStoreError("Business use percent must be between 0 and 100.")
        pct_text = _money_text(pct)
    expense_total = _decimal(raw["expense_total"], "Expense total", 2)
    if expense_total < 0:
        raise VehicleStoreError("Expense total cannot be negative.")
    evidence = raw["evidence_trip_ids"]
    if not isinstance(evidence, list) or any(not isinstance(t, str) or t not in trip_ids for t in evidence):
        raise VehicleStoreError("A saved vehicle claim has damaged evidence trip ids.")
    if evidence != sorted(set(evidence)):
        raise VehicleStoreError("A saved vehicle claim has damaged evidence trip ids.")
    start = _odometer(raw["odometer_start"], "Odometer start")
    end = _odometer(raw["odometer_end"], "Odometer end")
    if bool(start) != bool(end):
        raise VehicleStoreError("A saved vehicle claim needs both odometer readings or neither.")
    if start and int(end) <= int(start):
        raise VehicleStoreError("Claim odometer end must be after odometer start.")
    return {"vehicle_id": vehicle_id, "year": year, "method": raw["method"],
            "amount": _money_text(amount), "rate": rate_text, "rate_source": rate_source,
            "business_miles": _miles_text(business_miles), "business_use_percent": pct_text,
            "expense_total": _money_text(expense_total), "evidence_trip_ids": list(evidence),
            "odometer_start": start, "odometer_end": end,
            "claimed_at": _iso_date(raw["claimed_at"], "Claim date"),
            "source": _text(raw["source"], "Claim source", 300, required=True)}


def _validated(raw):
    allowed = {"vehicles", "trips", "expenses", "claims"}
    if not isinstance(raw, dict) or "vehicles" not in raw or "trips" not in raw or set(raw) - allowed:
        raise VehicleStoreError("Saved vehicles data has an unexpected shape.")
    if not isinstance(raw["vehicles"], list) or not isinstance(raw["trips"], list):
        raise VehicleStoreError("Saved vehicles data has an unexpected shape.")
    raw_expenses = raw.get("expenses", [])
    raw_claims = raw.get("claims", [])
    if not isinstance(raw_expenses, list) or not isinstance(raw_claims, list):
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
    expenses = []
    expense_ids = set()
    for item in raw_expenses:
        record = _expense_record(item, by_id)
        if record["expense_id"] in expense_ids:
            raise VehicleStoreError("A vehicle expense id is saved twice.")
        expense_ids.add(record["expense_id"])
        expenses.append(record)
    claims = []
    claim_keys = set()
    for item in raw_claims:
        record = _claim_record(item, by_id, trip_ids)
        key = (record["vehicle_id"], record["year"])
        if key in claim_keys:
            raise VehicleStoreError("A claim for the same vehicle and year is saved twice.")
        claim_keys.add(key)
        claims.append(record)
    return {"vehicles": vehicles, "trips": trips, "expenses": expenses, "claims": claims}


def _empty():
    return {"vehicles": [], "trips": [], "expenses": [], "claims": []}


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
        if any(e["vehicle_id"] == vehicle_id for e in data["expenses"]):
            raise VehicleStoreError("A vehicle with expenses cannot be deleted.")
        if any(c["vehicle_id"] == vehicle_id for c in data["claims"]):
            raise VehicleStoreError("A vehicle with a saved deduction claim cannot be deleted.")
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
        if any(trip_id in claim["evidence_trip_ids"] for claim in data["claims"]):
            raise VehicleStoreError("A trip that supports a saved deduction claim cannot be deleted.")
        data["trips"] = [t for t in data["trips"] if t["trip_id"] != trip_id]
        return data, _view_trip(found)

    return update_group(store, GROUP, _empty, mutate)


# --- actual expenses and saved claims -------------------------------------

def list_expenses(store, vehicle_id=None, year=None):
    """Saved vehicle expenses, optionally filtered by vehicle and/or year. Amounts are Decimals."""
    data = _load(store)
    out = []
    for item in _filter(data["expenses"], vehicle_id, year):
        view = dict(item)
        view["amount"] = Decimal(item["amount"])
        out.append(view)
    return out


def add_expense(store, fields):
    """Save one actual vehicle expense with its source evidence."""
    if not isinstance(fields, dict):
        raise VehicleStoreError("Expense fields must be a mapping.")
    allowed = {"vehicle_id", "date", "category", "amount", "description", "source"}
    unknown = set(fields) - allowed
    if unknown:
        raise VehicleStoreError(f"Unknown expense field {sorted(unknown)[0]!r}.")

    def mutate(raw):
        data = _validated(raw)
        by_id = {v["vehicle_id"]: v for v in data["vehicles"]}
        record = _expense_record({"expense_id": uuid4().hex, "vehicle_id": fields.get("vehicle_id", ""),
                                  "date": fields.get("date", ""), "category": fields.get("category", ""),
                                  "amount": fields.get("amount", ""),
                                  "description": fields.get("description", ""),
                                  "source": fields.get("source", "")}, by_id)
        data["expenses"].append(record)
        view = dict(record)
        view["amount"] = Decimal(record["amount"])
        return data, view

    return update_group(store, GROUP, _empty, mutate)


def delete_expense(store, expense_id):
    """Remove one vehicle expense by id."""
    def mutate(raw):
        data = _validated(raw)
        found = next((e for e in data["expenses"] if e["expense_id"] == expense_id), None)
        if found is None:
            raise VehicleStoreError("That vehicle expense does not exist.")
        if any(claim["method"] == "actual" and claim["vehicle_id"] == found["vehicle_id"]
               and claim["year"] == int(found["date"][:4]) for claim in data["claims"]):
            raise VehicleStoreError("An expense supporting a saved actual-expense claim cannot be deleted.")
        data["expenses"] = [e for e in data["expenses"] if e["expense_id"] != expense_id]
        view = dict(found)
        view["amount"] = Decimal(found["amount"])
        return data, view

    return update_group(store, GROUP, _empty, mutate)


def expense_total(store, vehicle_id, year):
    """Sum of saved actual expenses for one vehicle-year as an exact Decimal."""
    return sum((e["amount"] for e in list_expenses(store, vehicle_id, year)), Decimal("0.00"))


def _trip_objects(raw_trips):
    trips = []
    for item in raw_trips:
        if not item["odometer_start"] or not item["odometer_end"]:
            continue
        trips.append(Trip(item["vehicle_id"], item["date"], Decimal(item["miles"]), item["purpose"],
                          int(item["odometer_start"]), int(item["odometer_end"])))
    return trips


def odometer_chain_issues(store, vehicle_id=None, year=None):
    """Gaps, overlaps or distance mismatches in saved trips with odometer readings."""
    data = _load(store)
    selected = _filter(data["trips"], vehicle_id, year)
    issues = check_odometer_chain(_trip_objects(selected))
    return [{"vehicle_id": issue.vehicle_id, "kind": issue.kind, "miles": _miles_text(issue.miles),
             "detail": issue.detail} for issue in issues]


def save_claim(store, vehicle_id, year, method, *, rate=None, rate_source="",
               odometer_start=None, odometer_end=None, source="", claimed_at=None):
    """Save the mileage or actual-expense claim for one vehicle-year, never both.

    A second claim for the same vehicle-year is refused. Mileage needs a rate and its source;
    actual needs saved expenses and a source. Optional year odometer readings must reconcile
    exactly to the saved trip miles. The claim keeps method, amount, evidence trip ids,
    business-use percent, odometer readings and source.
    """
    vid = vehicle_id if isinstance(vehicle_id, str) and vehicle_id.strip() else ""
    if not vid:
        raise VehicleStoreError("Choose a vehicle first.")
    if method not in METHODS:
        raise VehicleStoreError("Claim method must be mileage or actual.")
    year = _year(year)
    reason_source = _text(source, "Claim source", 300, required=True)
    rate_value, rate_source_text = None, _text(rate_source, "Rate source", 200)

    def mutate(raw):
        data = _validated(raw)
        if not any(v["vehicle_id"] == vid for v in data["vehicles"]):
            raise VehicleStoreError("That vehicle does not exist.")
        existing = next((c for c in data["claims"] if c["vehicle_id"] == vid and c["year"] == year), None)
        if existing is not None:
            if existing["method"] != method:
                raise VehicleStoreError(f"{vid} {year} already claims {existing['method']}; "
                                        "mileage and actual cannot both apply.")
            raise VehicleStoreError(f"{vid} {year} {method} is already claimed.")
        trips = [_view_trip(t) for t in _filter(data["trips"], vid, year)]
        totals = trip_totals(trips, vid, year)
        if not trips or totals["total"] == 0:
            raise VehicleStoreError("No saved trips support a deduction claim for that vehicle and year.")
        percent = business_use_percent(trips, vid, year)
        start_raw = _odometer(odometer_start, "Odometer start")
        end_raw = _odometer(odometer_end, "Odometer end")
        if bool(start_raw) != bool(end_raw):
            raise VehicleStoreError("Give both year odometer readings or neither.")
        if start_raw and end_raw:
            if int(end_raw) <= int(start_raw):
                raise VehicleStoreError("Odometer end must be after odometer start.")
            if Decimal(int(end_raw) - int(start_raw)) != totals["total"]:
                raise VehicleStoreError("Saved trip miles do not reconcile to the year odometer readings.")
        expense_sum = expense_total(store, vid, year)
        try:
            if method == "mileage":
                if not rate_source_text:
                    raise VehicleStoreError("A mileage rate needs its source (authority and year).")
                if rate is None or (isinstance(rate, str) and not rate.strip()):
                    raise VehicleStoreError("A mileage claim needs a rate.")
                rate_value = _decimal(rate, "Rate", 4)
                if rate_value < 0 or rate_value > Decimal("10"):
                    raise VehicleStoreError("Rate must be between 0 and 10 per mile.")
                claim = claim_deduction(VehicleYear(vid, year), "mileage",
                                        business_miles=totals["business"], rate=rate_value,
                                        rate_source=rate_source_text)
                rate_text = format(rate_value.normalize(), "f")
                expense_text = _money_text(expense_sum)
            else:
                if expense_sum <= 0:
                    raise VehicleStoreError("Actual-expense claim needs saved vehicle expenses for that year.")
                claim = claim_deduction(VehicleYear(vid, year), "actual", total_expenses=expense_sum,
                                        business_use_pct=percent)
                rate_text, expense_text = "", _money_text(expense_sum)
        except MileageError as error:
            raise VehicleStoreError(str(error)) from None
        record = _claim_record({
            "vehicle_id": vid, "year": year, "method": method, "amount": _money_text(claim.amount),
            "rate": rate_text, "rate_source": rate_source_text,
            "business_miles": _miles_text(totals["business"]),
            "business_use_percent": _money_text(percent) if percent is not None else "",
            "expense_total": expense_text, "evidence_trip_ids": sorted(t["trip_id"] for t in trips),
            "odometer_start": start_raw, "odometer_end": end_raw,
            "claimed_at": _iso_date(claimed_at or date.today().isoformat(), "Claim date"),
            "source": reason_source}, {v["vehicle_id"]: v for v in data["vehicles"]},
            {t["trip_id"] for t in data["trips"]})
        data["claims"].append(record)
        view = _claim_view(record)
        return data, view

    return update_group(store, GROUP, _empty, mutate)


def _claim_view(record):
    view = dict(record)
    for key in ("amount", "business_miles", "expense_total"):
        view[key] = Decimal(record[key])
    view["business_use_percent"] = (Decimal(record["business_use_percent"])
                                    if record["business_use_percent"] else None)
    view["rate"] = Decimal(record["rate"]) if record["rate"] else None
    return view


def get_claim(store, vehicle_id, year):
    """The saved claim for one vehicle-year, or None."""
    year = _year(year)
    data = _load(store)
    found = next((c for c in data["claims"] if c["vehicle_id"] == vehicle_id and c["year"] == year), None)
    return _claim_view(found) if found is not None else None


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


def year_summary(store, vehicle_id, year, rate=None, rate_source="", odometer_start=None,
                 odometer_end=None):
    """Business-use summary for one vehicle and year.

    rate and rate_source are caller input. Without a rate no deduction is shown unless a saved
    claim exists; a rate without a non-empty source is refused. Returns totals, business-use
    percent, saved actual expenses, the actual-expense alternative, saved claim and odometer
    chain issues. No deduction method is selected here; use save_claim to lock one.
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
    actual_expense = expense_total(store, vehicle_id, year)
    actual_alt = ((actual_expense * percent / 100).quantize(CENT, rounding=ROUND_HALF_UP)
                  if percent is not None else None)
    saved_claim = get_claim(store, vehicle_id, year)
    start_raw = _odometer(odometer_start, "Odometer start")
    end_raw = _odometer(odometer_end, "Odometer end")
    if bool(start_raw) != bool(end_raw):
        raise VehicleStoreError("Give both year odometer readings or neither.")
    if start_raw and end_raw:
        if int(end_raw) <= int(start_raw):
            raise VehicleStoreError("Odometer end must be after odometer start.")
        if Decimal(int(end_raw) - int(start_raw)) != totals["total"]:
            raise VehicleStoreError("Saved trip miles do not reconcile to the year odometer readings.")
    clean_rate = None
    if not (rate is None or (isinstance(rate, str) and not rate.strip())):
        clean_rate = _decimal(rate, "Rate", 4)
        if clean_rate < 0:
            raise VehicleStoreError("Rate cannot be negative.")
        if clean_rate > Decimal("10"):
            raise VehicleStoreError("Rate cannot be more than 10 per mile.")
        if not source:
            raise VehicleStoreError("A mileage rate needs its source (authority and year).")
    if saved_claim is not None:
        if clean_rate is not None and (saved_claim["method"] != "mileage"
                                       or clean_rate != saved_claim["rate"]
                                       or source != saved_claim["rate_source"]):
            raise VehicleStoreError(
                f"{vehicle_id} {year} already has a saved {saved_claim['method']} claim; "
                "a different mileage method or rate cannot be shown.")
        deduction = saved_claim["amount"]
        reason = f"Saved {saved_claim['method']} claim for {year}."
        method = saved_claim["method"]
    elif clean_rate is None:
        deduction, reason, method = None, "No rate was given, so no deduction is shown.", None
    else:
        try:
            claim = claim_deduction(VehicleYear(vehicle_id, year), "mileage",
                                    business_miles=totals["business"], rate=clean_rate, rate_source=source)
        except MileageError as error:
            raise VehicleStoreError(str(error)) from None
        deduction, reason, method = claim.amount, "", "mileage"
    issues = odometer_chain_issues(store, vehicle_id, year)
    return {"vehicle_id": vehicle_id, "vehicle_name": vehicle["name"], "year": year, "totals": totals,
            "business_use_percent": percent, "rate": clean_rate, "rate_source": source,
            "deduction": _money_text(deduction) if deduction is not None else None,
            "deduction_reason": reason, "deduction_method": method,
            "expense_total": _money_text(actual_expense),
            "actual_deduction": _money_text(actual_alt) if actual_alt is not None else None,
            "saved_claim": saved_claim,
            "odometer_start": start_raw, "odometer_end": end_raw,
            "evidence_trip_ids": [t["trip_id"] for t in trips],
            "odometer_issues": issues}


def annual_vehicle_csv(store, vehicle_id, year, rate=None, rate_source="", odometer_start=None,
                       odometer_end=None):
    """CSV annual vehicle report with method, amounts, source evidence and odometer issues."""
    summary = year_summary(store, vehicle_id, year, rate, rate_source, odometer_start, odometer_end)
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["vehicle_id", "vehicle_name", "year", "business_miles", "personal_miles",
                     "commuting_miles", "other_miles", "total_miles", "business_use_percent",
                     "deduction_method", "deduction", "rate", "rate_source", "expense_total",
                     "actual_deduction", "odometer_start", "odometer_end", "evidence_trip_ids",
                     "odometer_issues", "claim_source"])
    claim = summary["saved_claim"]
    writer.writerow([
        summary["vehicle_id"], summary["vehicle_name"], summary["year"],
        _miles_text(summary["totals"]["business"]), _miles_text(summary["totals"]["personal"]),
        _miles_text(summary["totals"]["commuting"]), _miles_text(summary["totals"]["other"]),
        _miles_text(summary["totals"]["total"]),
        "" if summary["business_use_percent"] is None else _money_text(summary["business_use_percent"]),
        summary["deduction_method"] or "", summary["deduction"] or "",
        "" if summary["rate"] is None else format(summary["rate"].normalize(), "f"),
        summary["rate_source"], summary["expense_total"], summary["actual_deduction"] or "",
        summary["odometer_start"], summary["odometer_end"],
        ";".join(summary["evidence_trip_ids"]),
        ";".join(f"{i['kind']}:{i['miles']}" for i in summary["odometer_issues"]),
        claim["source"] if claim is not None else "",
    ])
    return out.getvalue()
