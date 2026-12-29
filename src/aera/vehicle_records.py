"""Persisted vehicle records, evidence, annual reports and ledger tie-out.

The durable state lives in the existing ``mileage`` record group so older files and the
worksheet screens keep their rows. Extra keys in that group hold evidence metadata and
content, actual expense records, deduction claims and the legacy worksheet rows.

Rules kept here:
- vehicle IDs, trip IDs, evidence IDs and expense IDs are stable and unique;
- every linked evidence file has a SHA-256, size, kind and a vehicle/trip/year link;
- an annual report checks every trip's odometer readings and verifies evidence hashes;
- one deduction method per vehicle-year is persisted and locks that vehicle-year;
- actual expenses are reconciled to postings by account, date and amount without
  inserting balancing entries or changing amounts.

Nothing in this module posts to the ledger. Exports contain the report only.
"""
from __future__ import annotations

import base64
import binascii
import copy
import csv
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from io import BytesIO, StringIO
from pathlib import Path
import uuid

from aera import security
from aera.company_records import load_state, update_group
from aera.mileage import (
    MileageError, PURPOSES, Trip, VehicleYear, business_use_percentage,
    check_odometer_chain, claim_deduction,
)
from aera.vehicles import VehicleLog, annual_vehicle_report

GROUP = "mileage"
CENT = Decimal("0.01")
MAX_EVIDENCE_BYTES = 10 * 1024 * 1024
MAX_TOTAL_EVIDENCE_BYTES = 50 * 1024 * 1024
EVIDENCE_KINDS = (
    "receipt", "fuel_receipt", "maintenance_invoice", "repair_invoice", "insurance",
    "registration", "odometer_photo", "trip_log", "other",
)
_ROW_KEYS = ("vehicles", "trips", "claims", "expenses", "evidence")


class VehicleRecordError(MileageError):
    """A refused or invalid vehicle record operation. Nothing was changed."""


class VehicleTieOutError(VehicleRecordError):
    """Recorded actual expenses do not agree with the supplied or saved postings."""

    def __init__(self, message, report):
        super().__init__(message)
        self.report = report


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _raw_state(store):
    raw = load_state(store).get(GROUP)
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise VehicleRecordError("Saved vehicle records are damaged: the mileage group is not an object.")
    return raw


def _rows(state, key):
    value = state.get(key)
    if value is None:
        return []
    if not isinstance(value, list):
        raise VehicleRecordError(f"Saved vehicle records are damaged: {key} is not a list.")
    return value


def _mutate(store, change):
    """Load, change and save the mileage group atomically. change(state) returns the result."""
    security.permit(store.path, "records")

    def run(current):
        state = copy.deepcopy(current) if isinstance(current, dict) else {}
        if not isinstance(state, dict):
            raise VehicleRecordError("Saved vehicle records are damaged.")
        for key in _ROW_KEYS:
            if key in state and not isinstance(state[key], list):
                raise VehicleRecordError(f"Saved vehicle records are damaged: {key} is not a list.")
        result = change(state)
        return state, result

    return update_group(store, GROUP, dict, run)


def _text(value, name, limit=200):
    if not isinstance(value, str) or not value.strip() or value != value.strip() or len(value) > limit:
        raise VehicleRecordError(f"{name} must be 1 to {limit} characters without leading or trailing blanks.")
    if any(ord(ch) < 32 for ch in value):
        raise VehicleRecordError(f"{name} contains a control character.")
    return value


def _identifier(value, name, limit=120):
    return _text(value, name, limit)


def _safe_file_name(file_name):
    if (not isinstance(file_name, str) or not file_name or file_name != file_name.strip()
            or "/" in file_name or "\\" in file_name or ".." in file_name or len(file_name) > 200
            or any(ord(ch) < 32 for ch in file_name)):
        raise VehicleRecordError(f"unsafe evidence file name {file_name!r}")
    return file_name


def _year(value):
    if isinstance(value, bool) or not isinstance(value, int) or not 1900 <= value <= 9999:
        raise VehicleRecordError("year must be a four-digit whole number such as 2026.")
    return value


def _iso_date(value, name="date"):
    if not isinstance(value, str) or len(value) != 10:
        raise VehicleRecordError(f"{name} must be YYYY-MM-DD.")
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        raise VehicleRecordError(f"{name} must be a real date in YYYY-MM-DD form.") from None
    if parsed.isoformat() != value:
        raise VehicleRecordError(f"{name} must be YYYY-MM-DD.")
    return value


def _number(value, name, *, allow_negative=False, cents=False):
    if isinstance(value, bool) or isinstance(value, float):
        raise VehicleRecordError(f"{name} must be an exact decimal, not a float.")
    if isinstance(value, Decimal):
        number = value
    elif isinstance(value, str):
        try:
            number = Decimal(value.strip())
        except InvalidOperation:
            raise VehicleRecordError(f"{name} is not a number.") from None
    else:
        raise VehicleRecordError(f"{name} must be a Decimal or exact decimal text.")
    if not number.is_finite():
        raise VehicleRecordError(f"{name} must be finite.")
    if not allow_negative and number < 0:
        raise VehicleRecordError(f"{name} cannot be negative.")
    if cents and number != number.quantize(CENT):
        raise VehicleRecordError(f"{name} cannot have more than two decimal places.")
    return number


def _whole(value, name, *, minimum=0):
    # Older worksheet rows were saved as text from table cells; accept plain digit text too.
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    if isinstance(value, bool) or not isinstance(value, int):
        raise VehicleRecordError(f"{name} must be a whole number.")
    if value < minimum:
        raise VehicleRecordError(f"{name} must be at least {minimum}.")
    return value


# --- vehicles and trips ---------------------------------------------------------------

def _vehicle_from_row(row):
    if isinstance(row, dict):
        return _identifier(row.get("vehicle_id"), "vehicle_id"), _text(row.get("description"), "description")
    if isinstance(row, (list, tuple)) and len(row) >= 2:
        return _identifier(row[0], "vehicle_id"), _text(row[1], "description")
    raise VehicleRecordError("Saved vehicle record is damaged.")


def _vehicles(state):
    return [_vehicle_from_row(row) for row in _rows(state, "vehicles")]


def list_vehicles(store):
    """All saved vehicles, in saved order."""
    return [{"vehicle_id": vid, "description": desc} for vid, desc in _vehicles(_raw_state(store))]


def get_vehicle(store, vehicle_id):
    _identifier(vehicle_id, "vehicle_id")
    for vid, desc in _vehicles(_raw_state(store)):
        if vid == vehicle_id:
            return {"vehicle_id": vid, "description": desc}
    raise VehicleRecordError(f"unknown vehicle {vehicle_id!r}")


def add_vehicle(store, vehicle_id, description):
    """Save a vehicle once. Its ID is stable and cannot be reused."""
    vid = _identifier(vehicle_id, "vehicle_id")
    desc = _text(description, "description")

    def change(state):
        if any(existing == vid for existing, _desc in _vehicles(state)):
            raise VehicleRecordError(f"duplicate vehicle {vid!r}")
        state.setdefault("vehicles", []).append([vid, desc])
        return {"vehicle_id": vid, "description": desc}

    return _mutate(store, change)


def _trip_row_from_dict(row):
    if isinstance(row, dict):
        trip_id = _identifier(row.get("trip_id"), "trip_id")
        vehicle_id = _identifier(row.get("vehicle_id"), "vehicle_id")
        trip_date = _iso_date(row.get("trip_date"), "trip date")
        miles = _number(row.get("miles"), "trip miles")
        purpose = row.get("purpose")
        start = _whole(row.get("odometer_start"), "odometer_start")
        end = _whole(row.get("odometer_end"), "odometer_end")
    elif isinstance(row, (list, tuple)) and len(row) >= 7:
        trip_id = _identifier(row[0], "trip_id")
        vehicle_id = _identifier(row[1], "vehicle_id")
        trip_date = _iso_date(row[2], "trip date")
        miles = _number(row[3], "trip miles")
        purpose = row[4]
        start = _whole(row[5], "odometer_start")
        end = _whole(row[6], "odometer_end")
    else:
        raise VehicleRecordError("Saved trip record is damaged.")
    if purpose not in PURPOSES:
        raise VehicleRecordError(f"unsupported purpose: {purpose!r}")
    Trip(vehicle_id, trip_date, miles, purpose, start, end)
    if end - start != miles:
        raise VehicleRecordError(
            f"trip {trip_id}: miles {miles} do not match the odometer readings ({start} to {end}).")
    return {"trip_id": trip_id, "vehicle_id": vehicle_id, "trip_date": trip_date, "miles": miles,
            "purpose": purpose, "odometer_start": start, "odometer_end": end}


def _trip_rows(state):
    return [_trip_row_from_dict(row) for row in _rows(state, "trips")]


def _trip_row_json(trip):
    return [trip["trip_id"], trip["vehicle_id"], trip["trip_date"], format(trip["miles"], "f"),
            trip["purpose"], trip["odometer_start"], trip["odometer_end"]]


def list_trips(store, vehicle_id=None, year=None):
    """Saved trips, optionally filtered by vehicle and calendar year."""
    rows = _trip_rows(_raw_state(store))
    if vehicle_id is not None:
        rows = [t for t in rows if t["vehicle_id"] == vehicle_id]
    if year is not None:
        year = _year(year)
        rows = [t for t in rows if t["trip_date"].startswith(f"{year}-")]
    return rows


def get_trip(store, trip_id):
    _identifier(trip_id, "trip_id")
    for trip in _trip_rows(_raw_state(store)):
        if trip["trip_id"] == trip_id:
            return trip
    raise VehicleRecordError(f"unknown trip {trip_id!r}")


def add_trip(store, trip_id, vehicle_id, trip_date, miles, purpose, odometer_start, odometer_end):
    """Save a trip with a stable ID. Refuses duplicates, bad readings and claimed years."""
    trip = _trip_row_from_dict({"trip_id": trip_id, "vehicle_id": vehicle_id, "trip_date": trip_date,
                                "miles": miles, "purpose": purpose, "odometer_start": odometer_start,
                                "odometer_end": odometer_end})

    def change(state):
        vehicles = {vid for vid, _desc in _vehicles(state)}
        if trip["vehicle_id"] not in vehicles:
            raise VehicleRecordError(f"unknown vehicle {trip['vehicle_id']!r}")
        if any(existing["trip_id"] == trip["trip_id"] for existing in _trip_rows(state)):
            raise VehicleRecordError(f"duplicate trip {trip['trip_id']!r}")
        claim = _find_claim(state, trip["vehicle_id"], int(trip["trip_date"][:4]))
        if claim is not None:
            raise VehicleRecordError(
                f"{trip['vehicle_id']} {trip['trip_date'][:4]} already uses the {claim['method']} method; "
                "trips in a claimed year cannot be changed.")
        state.setdefault("trips", []).append(_trip_row_json(trip))
        return trip

    return _mutate(store, change)


def add_trip_record(store, item):
    """Dictionary-shaped wrapper for add_trip, matching the old VehicleLog shape."""
    if not isinstance(item, dict):
        raise VehicleRecordError("A trip must be an object.")
    missing = [key for key in ("trip_id", "vehicle_id", "trip_date", "miles", "purpose",
                               "odometer_start", "odometer_end") if key not in item]
    if missing:
        raise VehicleRecordError(f"trip is missing: {', '.join(missing)}")
    return add_trip(store, item["trip_id"], item["vehicle_id"], item["trip_date"], item["miles"],
                    item["purpose"], item["odometer_start"], item["odometer_end"])


# --- evidence -------------------------------------------------------------------------

def _linked_evidence_public(row):
    """Validate and return public evidence metadata after verifying its stored hash."""
    if not isinstance(row, dict):
        raise VehicleRecordError("Saved evidence record is damaged.")
    evidence_id = _identifier(row.get("evidence_id"), "evidence_id")
    file_name = _safe_file_name(row.get("file_name"))
    kind = row.get("kind")
    if kind not in EVIDENCE_KINDS:
        raise VehicleRecordError(f"evidence {evidence_id}: unsupported kind {kind!r}")
    try:
        data = base64.b64decode(str(row.get("content_b64", "")).encode("ascii"), validate=True)
    except (ValueError, binascii.Error, UnicodeEncodeError):
        raise VehicleRecordError(f"evidence {evidence_id}: content is damaged") from None
    import hashlib
    if len(data) != row.get("size") or hashlib.sha256(data).hexdigest() != row.get("sha256"):
        raise VehicleRecordError(f"evidence {evidence_id}: content does not match its stored hash")
    return {
        "evidence_id": evidence_id, "file_name": file_name, "kind": kind,
        "sha256": row.get("sha256"), "size": row.get("size"),
        "vehicle_id": row.get("vehicle_id"), "trip_id": row.get("trip_id"), "year": row.get("year"),
        "added_by": row.get("added_by", ""), "added_at": row.get("added_at", ""),
    }


def _public_evidence(row, data=None):
    public = _linked_evidence_public(row)
    return (public, data) if data is not None else public


def _evidence_rows(state):
    return _rows(state, "evidence")


def list_evidence(store, vehicle_id=None, trip_id=None, year=None):
    """Evidence metadata (never content), optionally filtered by its links."""
    rows = _evidence_rows(_raw_state(store))
    if vehicle_id is not None:
        rows = [r for r in rows if r.get("vehicle_id") == vehicle_id]
    if trip_id is not None:
        rows = [r for r in rows if r.get("trip_id") == trip_id]
    if year is not None:
        rows = [r for r in rows if r.get("year") == _year(year)]
    return [_linked_evidence_public(row) for row in rows]


def read_evidence(store, evidence_id):
    """Return (metadata, bytes) after verifying the SHA-256 and size."""
    row = next((r for r in _evidence_rows(_raw_state(store))
                if isinstance(r, dict) and r.get("evidence_id") == evidence_id), None)
    if row is None:
        raise VehicleRecordError(f"missing evidence {evidence_id!r}")
    public = _linked_evidence_public(row)
    data = base64.b64decode(row["content_b64"].encode("ascii"), validate=True)
    return public, data


def verify_evidence(store, evidence_id):
    """Verify one evidence record and return its public metadata."""
    public, _data = read_evidence(store, evidence_id)
    return public


def verify_all_evidence(store):
    """Verify every saved evidence record; return the count."""
    rows = _evidence_rows(_raw_state(store))
    for row in rows:
        _linked_evidence_public(row)
    return len(rows)


def add_evidence(store, file_name, data, kind, *, vehicle_id=None, trip_id=None, year=None,
                 evidence_id=None, added_by=""):
    """Attach evidence bytes to a trip, vehicle and/or year.

    A trip link fills the missing vehicle and year after checking they agree. At least one
    of trip_id, vehicle_id or year is required. The content is stored once with SHA-256.
    """
    _safe_file_name(file_name)
    if kind not in EVIDENCE_KINDS:
        raise VehicleRecordError(f"kind must be one of: {', '.join(EVIDENCE_KINDS)}")
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise VehicleRecordError("evidence content is empty")
    payload = bytes(data)
    if len(payload) > MAX_EVIDENCE_BYTES:
        raise VehicleRecordError(f"evidence is larger than {MAX_EVIDENCE_BYTES} bytes")
    identifier = _identifier(evidence_id, "evidence_id") if evidence_id is not None else uuid.uuid4().hex
    if year is not None:
        year = _year(year)
    if vehicle_id is not None:
        vehicle_id = _identifier(vehicle_id, "vehicle_id")
    if trip_id is not None:
        trip_id = _identifier(trip_id, "trip_id")
    if trip_id is None and vehicle_id is None and year is None:
        raise VehicleRecordError("evidence needs a trip, a vehicle or a year link.")

    def change(state):
        vehicles = {vid for vid, _desc in _vehicles(state)}
        trips = {t["trip_id"]: t for t in _trip_rows(state)}
        link_vehicle, link_year = vehicle_id, year
        if trip_id is not None:
            trip = trips.get(trip_id)
            if trip is None:
                raise VehicleRecordError(f"unknown trip {trip_id!r}")
            trip_year = int(trip["trip_date"][:4])
            if link_vehicle is not None and link_vehicle != trip["vehicle_id"]:
                raise VehicleRecordError(f"trip {trip_id} belongs to vehicle {trip['vehicle_id']}, not {link_vehicle}.")
            if link_year is not None and link_year != trip_year:
                raise VehicleRecordError(f"trip {trip_id} is in {trip_year}, not {link_year}.")
            link_vehicle, link_year = trip["vehicle_id"], trip_year
        if link_vehicle is not None and link_vehicle not in vehicles:
            raise VehicleRecordError(f"unknown vehicle {link_vehicle!r}")
        rows = _evidence_rows(state)
        if any(isinstance(r, dict) and r.get("evidence_id") == identifier for r in rows):
            raise VehicleRecordError(f"evidence id {identifier!r} already used")
        import hashlib
        digest = hashlib.sha256(payload).hexdigest()
        total = sum(int(r.get("size", 0)) for r in rows if isinstance(r, dict))
        if total + len(payload) > MAX_TOTAL_EVIDENCE_BYTES:
            raise VehicleRecordError("evidence in this company would exceed the total size limit")
        if any(isinstance(r, dict) and r.get("sha256") == digest and r.get("vehicle_id") == link_vehicle
               and r.get("trip_id") == trip_id and r.get("year") == link_year for r in rows):
            raise VehicleRecordError("identical evidence is already linked to that record")
        record = {
            "evidence_id": identifier, "file_name": file_name, "kind": kind, "sha256": digest,
            "size": len(payload), "vehicle_id": link_vehicle, "trip_id": trip_id, "year": link_year,
            "content_b64": base64.b64encode(payload).decode("ascii"),
            "added_by": str(added_by or "")[:200], "added_at": _now(),
        }
        state.setdefault("evidence", []).append(record)
        return _linked_evidence_public(record)

    _mutate(store, change)
    return read_evidence(store, identifier)[0]


# --- claims and actual expenses -------------------------------------------------------

def _claim_public(row):
    if not isinstance(row, dict):
        raise VehicleRecordError("Saved deduction claim is damaged.")
    return dict(row)


def _claim_rows(state):
    rows = _rows(state, "claims")
    for row in rows:
        _claim_public(row)
    return rows


def _find_claim(state, vehicle_id, year):
    for row in _claim_rows(state):
        if row.get("vehicle_id") == vehicle_id and row.get("year") == year:
            return row
    return None


def get_claim(store, vehicle_id, year):
    """The persisted deduction claim for one vehicle-year, or None."""
    return _find_claim(_raw_state(store), vehicle_id, _year(year))


def list_claims(store):
    return [dict(row) for row in _claim_rows(_raw_state(store))]


def _expense_public(row):
    if not isinstance(row, dict):
        raise VehicleRecordError("Saved vehicle expense is damaged.")
    try:
        amount = _number(row.get("amount"), "amount", cents=True)
    except VehicleRecordError:
        raise
    return {
        "expense_id": _identifier(row.get("expense_id"), "expense_id"),
        "vehicle_id": _identifier(row.get("vehicle_id"), "vehicle_id"),
        "expense_date": _iso_date(row.get("expense_date"), "expense date"),
        "amount": amount, "account": _identifier(row.get("account"), "account"),
        "description": str(row.get("description", "")),
        "posting_id": (str(row.get("posting_id")) if row.get("posting_id") else None),
        "added_at": row.get("added_at", ""),
    }


def _expense_rows(state, vehicle_id=None, year=None):
    rows = [_expense_public(row) for row in _rows(state, "expenses")]
    if vehicle_id is not None:
        rows = [r for r in rows if r["vehicle_id"] == vehicle_id]
    if year is not None:
        year = _year(year)
        rows = [r for r in rows if r["expense_date"].startswith(f"{year}-")]
    return rows


def list_expenses(store, vehicle_id=None, year=None):
    return _expense_rows(_raw_state(store), vehicle_id, year)


def add_expense(store, vehicle_id, expense_date, amount, account, description="", *,
                posting_id=None, expense_id=None):
    """Record an actual vehicle expense. It is deducted only at claim time; nothing is posted."""
    vid = _identifier(vehicle_id, "vehicle_id")
    day = _iso_date(expense_date, "expense date")
    value = _number(amount, "amount", cents=True)
    if value <= 0:
        raise VehicleRecordError("amount must be more than zero")
    acct = _identifier(account, "account")
    ident = _identifier(expense_id, "expense_id") if expense_id is not None else uuid.uuid4().hex
    link = _identifier(posting_id, "posting_id") if posting_id is not None else None
    row = {
        "expense_id": ident, "vehicle_id": vid, "expense_date": day, "amount": format(value, "f"),
        "account": acct, "description": str(description or "")[:500], "posting_id": link,
        "added_at": _now(),
    }

    def change(state):
        if vid not in {v for v, _d in _vehicles(state)}:
            raise VehicleRecordError(f"unknown vehicle {vid!r}")
        year = int(day[:4])
        claim = _find_claim(state, vid, year)
        if claim is not None:
            raise VehicleRecordError(
                f"{vid} {year} already uses the {claim['method']} method; expenses in a claimed year "
                "cannot be changed.")
        if any(existing["expense_id"] == ident for existing in _expense_rows(state)):
            raise VehicleRecordError(f"expense id {ident!r} already used")
        state.setdefault("expenses", []).append(row)
        return _expense_public(row)

    return _mutate(store, change)


def actual_expense_total(store, vehicle_id, year):
    rows = list_expenses(store, vehicle_id, year)
    return sum((row["amount"] for row in rows), Decimal("0.00"))


# --- reports --------------------------------------------------------------------------

def _decimal_or_error(value, name, *, allow_zero=True):
    return _number(value, name, allow_negative=False)


def _linked_evidence_for(state, *, vehicle_id, year, trip_id):
    rows = _evidence_rows(state)
    public_rows = []
    for row in rows:
        if not isinstance(row, dict):
            raise VehicleRecordError("Saved evidence record is damaged.")
        if row.get("trip_id") is not None:
            if row.get("trip_id") == trip_id and row.get("vehicle_id") == vehicle_id and row.get("year") == year:
                public_rows.append(_linked_evidence_public(row))
        elif trip_id is None and row.get("vehicle_id") == vehicle_id and row.get("year") == year:
            public_rows.append(_linked_evidence_public(row))
    return tuple(public_rows)


def _usage(state, vehicle_id, year, odometer_start, odometer_end, require_evidence=True):
    vid = _identifier(vehicle_id, "vehicle_id")
    year = _year(year)
    vehicles = {v: d for v, d in _vehicles(state)}
    if vid not in vehicles:
        raise VehicleRecordError(f"unknown vehicle {vid!r}")
    start = _decimal_or_error(odometer_start, "odometer_start")
    end = _decimal_or_error(odometer_end, "odometer_end")
    if end < start:
        raise VehicleRecordError("odometer_end precedes odometer_start")
    trips = [t for t in _trip_rows(state) if t["vehicle_id"] == vid and t["trip_date"].startswith(f"{year}-")]
    if not trips:
        raise VehicleRecordError(f"no trips for {vid} in {year}")
    plain_trips = [Trip(t["vehicle_id"], t["trip_date"], t["miles"], t["purpose"],
                        t["odometer_start"], t["odometer_end"]) for t in trips]
    issues = check_odometer_chain(plain_trips)
    if issues:
        first = issues[0]
        raise VehicleRecordError(f"{first.vehicle_id} {first.detail}: {first.kind} ({first.miles})")
    pct = business_use_percentage(plain_trips, end - start)
    business = sum((t.miles for t in plain_trips if t.purpose == "business"), Decimal("0"))
    trip_evidence, evidence_ids, trip_rows = {}, [], []
    for trip in trips:
        linked = _linked_evidence_for(state, vehicle_id=vid, year=year, trip_id=trip["trip_id"])
        if require_evidence and not linked:
            raise VehicleRecordError(f"trip {trip['trip_id']} has no attached evidence")
        trip_evidence[trip["trip_id"]] = linked
        evidence_ids.extend(e["evidence_id"] for e in linked)
        trip_rows.append({**trip, "evidence": linked})
    year_evidence = _linked_evidence_for(state, vehicle_id=vid, year=year, trip_id=None)
    evidence_ids.extend(e["evidence_id"] for e in year_evidence)
    return {
        "vehicle_id": vid, "description": vehicles[vid], "year": year,
        "odometer_start": start, "odometer_end": end, "total_miles": end - start,
        "trips": tuple(trip_rows), "business_miles": business, "business_use_pct": pct,
        "evidence_trip_ids": tuple(t["trip_id"] for t in trips),
        "trip_evidence": trip_evidence, "year_evidence": year_evidence,
        "evidence_ids": tuple(evidence_ids),
    }


def annual_report(store, vehicle_id, year, odometer_start, odometer_end, rate, rate_source, *,
                  require_evidence=True):
    """Persisted annual business-use report, with verified source evidence for each trip."""
    state = _raw_state(store)
    usage = _usage(state, vehicle_id, year, odometer_start, odometer_end, require_evidence)
    rate_value = _number(rate, "rate")
    if not isinstance(rate_source, str) or not rate_source.strip():
        raise VehicleRecordError("mileage rate requires a stated source (authority and year)")
    vid, year_value = usage["vehicle_id"], usage["year"]
    mileage_claim = claim_deduction(VehicleYear(vid, year_value), "mileage",
                                    business_miles=usage["business_miles"], rate=rate_value,
                                    rate_source=rate_source)
    expenses = _expense_rows(state, vid, year_value)
    actual_total = sum((e["amount"] for e in expenses), Decimal("0.00"))
    actual_claim = claim_deduction(VehicleYear(vid, year_value), "actual",
                                   total_expenses=actual_total, business_use_pct=usage["business_use_pct"])
    claim = _find_claim(state, vid, year_value)
    report = {
        **usage,
        "rate": rate_value, "rate_source": rate_source,
        "mileage_amount": mileage_claim.amount,
        "expenses": tuple(expenses), "actual_expenses_total": actual_total,
        "actual_amount": actual_claim.amount,
        "claimed_method": claim.get("method") if claim else None,
        "claim": dict(claim) if claim else None,
    }
    return report


def legacy_annual_report(store, vehicle_id, year, odometer_start, odometer_end, rate, rate_source):
    """Compatibility helper using the pure in-memory report over saved rows (no evidence check)."""
    state = _raw_state(store)
    log = VehicleLog()
    for vid, desc in _vehicles(state):
        log = log.add_vehicle(vid, desc)
    for trip in _trip_rows(state):
        log = log.add_trip({"trip_id": trip["trip_id"], "vehicle_id": trip["vehicle_id"],
                            "trip_date": trip["trip_date"], "miles": format(trip["miles"], "f"),
                            "purpose": trip["purpose"], "odometer_start": trip["odometer_start"],
                            "odometer_end": trip["odometer_end"]})
    return annual_vehicle_report(log, vehicle_id, year, odometer_start, odometer_end, rate, rate_source)


def compare_deductions(store, vehicle_id, year, odometer_start, odometer_end, rate, rate_source, *,
                       require_evidence=True, postings=None):
    """Compare mileage and actual-expense amounts for one vehicle-year without claiming either."""
    state = _raw_state(store)
    usage = _usage(state, vehicle_id, year, odometer_start, odometer_end, require_evidence)
    rate_value = _number(rate, "rate")
    if not isinstance(rate_source, str) or not rate_source.strip():
        raise VehicleRecordError("mileage rate requires a stated source (authority and year)")
    vid, year_value = usage["vehicle_id"], usage["year"]
    mileage_claim = claim_deduction(VehicleYear(vid, year_value), "mileage",
                                    business_miles=usage["business_miles"], rate=rate_value,
                                    rate_source=rate_source)
    expenses = _expense_rows(state, vid, year_value)
    total_expenses = sum((e["amount"] for e in expenses), Decimal("0.00"))
    actual_claim = claim_deduction(VehicleYear(vid, year_value), "actual",
                                   total_expenses=total_expenses, business_use_pct=usage["business_use_pct"])
    difference = actual_claim.amount - mileage_claim.amount
    higher = "equal" if difference == 0 else "actual" if difference > 0 else "mileage"
    claim = _find_claim(state, vid, year_value)
    result = {
        "vehicle_id": vid, "year": year_value, "business_miles": usage["business_miles"],
        "business_use_pct": usage["business_use_pct"], "total_expenses": total_expenses,
        "mileage_amount": mileage_claim.amount, "actual_amount": actual_claim.amount,
        "difference": difference, "higher": higher,
        "claimed_method": claim.get("method") if claim else None,
        "claim": dict(claim) if claim else None,
        "expenses": tuple(expenses), "evidence_ids": usage["evidence_ids"],
    }
    if postings is not None:
        result["ledger_tie_out"] = _ledger_tie_out(store, state, vid, year_value, postings)
    return result


def _save_claim(state, vid, year, method, claim, *, source, basis, evidence_ids, expense_ids=()):
    if _find_claim(state, vid, year) is not None:
        raise VehicleRecordError(f"{vid} {year} already has a deduction claim; a method cannot be changed.")
    record = {
        "claim_id": f"claim:{vid}:{year}", "vehicle_id": vid, "year": year, "method": method,
        "amount": format(claim.amount, "f"), "source": source, "basis": basis,
        "evidence_ids": list(evidence_ids), "expense_ids": list(expense_ids), "recorded_at": _now(),
    }
    state.setdefault("claims", []).append(record)
    return dict(record)


def claim_mileage(store, vehicle_id, year, odometer_start, odometer_end, rate, rate_source, *,
                  require_evidence=True, source=""):
    """Persist the mileage method for one vehicle-year. The choice cannot be changed later."""
    if not isinstance(rate_source, str) or not rate_source.strip():
        raise VehicleRecordError("mileage rate requires a stated source (authority and year)")
    source_text = source.strip() if isinstance(source, str) and source.strip() else rate_source

    def change(state):
        vid = _identifier(vehicle_id, "vehicle_id")
        year_value = _year(year)
        existing = _find_claim(state, vid, year_value)
        if existing is not None:
            raise VehicleRecordError(
                f"{vid} {year_value} already uses the {existing['method']} method; mileage and actual "
                "cannot both apply and a method cannot be changed.")
        usage = _usage(state, vid, year_value, odometer_start, odometer_end, require_evidence)
        rate_value = _number(rate, "rate")
        claim = claim_deduction(VehicleYear(vid, year_value), "mileage",
                                business_miles=usage["business_miles"], rate=rate_value,
                                rate_source=rate_source)
        return _save_claim(
            state, vid, year_value, "mileage", claim, source=source_text,
            basis={"odometer_start": str(odometer_start), "odometer_end": str(odometer_end),
                   "business_miles": str(usage["business_miles"]), "business_use_pct": str(usage["business_use_pct"]),
                   "rate": str(rate_value), "rate_source": rate_source},
            evidence_ids=usage["evidence_ids"])

    return _mutate(store, change)


def claim_actual(store, vehicle_id, year, odometer_start, odometer_end, source, *,
                 require_evidence=True, require_tied=True, postings=None):
    """Persist the actual-expense method for one vehicle-year after checking recorded expenses."""
    vid = _identifier(vehicle_id, "vehicle_id")
    year_value = _year(year)
    if not isinstance(source, str) or not source.strip():
        raise VehicleRecordError("an actual-expense claim needs a stated source")
    before = _raw_state(store)
    existing = _find_claim(before, vid, year_value)
    if existing is not None:
        raise VehicleRecordError(
            f"{vid} {year_value} already uses the {existing['method']} method; mileage and actual "
            "cannot both apply and a method cannot be changed.")
    if require_tied:
        tie_out = _tie_out(store, before, vid, year_value, postings)
        if not tie_out["ties"]:
            raise VehicleTieOutError(
                f"actual expenses for {vid} {year_value} do not tie to postings: recorded "
                f"{tie_out['recorded_total']} and matched ledger {tie_out['ledger_total']} "
                f"(difference {tie_out['difference']}). Nothing was claimed.", tie_out)

    def change(state):
        existing = _find_claim(state, vid, year_value)
        if existing is not None:
            raise VehicleRecordError(
                f"{vid} {year_value} already uses the {existing['method']} method; mileage and actual "
                "cannot both apply and a method cannot be changed.")
        usage = _usage(state, vid, year_value, odometer_start, odometer_end, require_evidence)
        expenses = _expense_rows(state, vid, year_value)
        if not expenses:
            raise VehicleRecordError(f"no actual vehicle expenses are recorded for {vid} {year_value}")
        total = sum((e["amount"] for e in expenses), Decimal("0.00"))
        claim = claim_deduction(VehicleYear(vid, year_value), "actual", total_expenses=total,
                                business_use_pct=usage["business_use_pct"])
        return _save_claim(
            state, vid, year_value, "actual", claim, source=source.strip(),
            basis={"odometer_start": str(odometer_start), "odometer_end": str(odometer_end),
                   "business_miles": str(usage["business_miles"]), "business_use_pct": str(usage["business_use_pct"]),
                   "total_expenses": str(total), "expense_ids": [e["expense_id"] for e in expenses]},
            evidence_ids=usage["evidence_ids"], expense_ids=[e["expense_id"] for e in expenses])

    return _mutate(store, change)


# --- ledger tie-out -------------------------------------------------------------------

def _posting_lines(postings, accounts, year):
    if not isinstance(postings, (list, tuple)):
        raise VehicleRecordError("postings must be a list of saved postings.")
    year_prefix = f"{year}-"
    lines = []
    for posting in postings:
        if not isinstance(posting, dict):
            raise VehicleRecordError("Each posting must be an object.")
        command_id = _identifier(posting.get("command_id"), "posting command_id")
        posted_on = _iso_date(posting.get("posted_on"), "posting date")
        splits = posting.get("splits")
        if not isinstance(splits, (list, tuple)):
            raise VehicleRecordError(f"posting {command_id}: splits must be a list")
        for index, split in enumerate(splits):
            if not isinstance(split, (list, tuple)) or len(split) < 2:
                raise VehicleRecordError(f"posting {command_id}: split {index} is damaged")
            account = _identifier(split[0], "split account")
            try:
                value = Decimal(str(split[1]))
            except InvalidOperation:
                raise VehicleRecordError(f"posting {command_id}: split {index} has an invalid amount") from None
            if not value.is_finite():
                raise VehicleRecordError(f"posting {command_id}: split {index} has a non-finite amount")
            if (posted_on.startswith(year_prefix) and account in accounts and value > 0):
                lines.append({"posting_id": command_id, "split_index": index, "posted_on": posted_on,
                              "account": account, "amount": value,
                              "description": str(posting.get("description", ""))})
    return lines


def _tie_out(store, state, vid, year_value, postings):
    expenses = _expense_rows(state, vid, year_value)
    if postings is None:
        postings = load_state(store).get("postings") or []
    accounts = {e["account"] for e in expenses}
    triples = {(e["account"], e["expense_date"], e["amount"]) for e in expenses}
    linked_ids = {e["posting_id"] for e in expenses if e["posting_id"]}
    all_lines = _posting_lines(postings, accounts, year_value)
    relevant = [line for line in all_lines
                if (line["account"], line["posted_on"], line["amount"]) in triples
                or line["posting_id"] in linked_ids]
    used, matched, unmatched_expenses = set(), [], []
    # Expenses with an explicit posting link are matched first so their hint is honored.
    ordered = sorted(expenses, key=lambda e: (0 if e["posting_id"] else 1, e["expense_id"]))
    for expense in ordered:
        triple_ok = lambda line, e=expense: (
            line["account"] == e["account"] and line["posted_on"] == e["expense_date"]
            and line["amount"] == e["amount"])
        chosen, reason = None, ""
        if expense["posting_id"]:
            options = [line for line in relevant
                       if line["posting_id"] == expense["posting_id"] and _key(line) not in used and triple_ok(line)]
            if options:
                chosen = options[0]
            else:
                linked_exists = any(line["posting_id"] == expense["posting_id"] for line in relevant)
                reason = ("linked posting does not match the expense account, date or amount"
                          if linked_exists else "linked posting is not in the supplied postings")
        else:
            options = [line for line in relevant if _key(line) not in used and triple_ok(line)]
            if len(options) == 1:
                chosen = options[0]
            elif not options:
                reason = "no posted line matches the expense account, date and amount"
            else:
                reason = f"{len(options)} posted lines match this expense; match is ambiguous"
        if chosen is None:
            unmatched_expenses.append({
                "expense_id": expense["expense_id"], "expense_date": expense["expense_date"],
                "account": expense["account"], "amount": expense["amount"],
                "posting_id": expense["posting_id"], "reason": reason,
            })
        else:
            used.add(_key(chosen))
            matched.append({
                "expense_id": expense["expense_id"], "posting_id": chosen["posting_id"],
                "split_index": chosen["split_index"], "expense_date": expense["expense_date"],
                "posted_on": chosen["posted_on"], "account": expense["account"],
                "amount": expense["amount"],
            })
    unmatched_ledger = []
    for line in relevant:
        if _key(line) in used:
            continue
        unmatched_ledger.append({
            "posting_id": line["posting_id"], "split_index": line["split_index"],
            "posted_on": line["posted_on"], "account": line["account"],
            "amount": line["amount"], "description": line["description"],
        })
    recorded_total = sum((e["amount"] for e in expenses), Decimal("0.00"))
    ledger_total = sum((m["amount"] for m in matched), Decimal("0.00"))
    difference = recorded_total - ledger_total
    return {
        "vehicle_id": vid, "year": year_value,
        "recorded_total": recorded_total, "ledger_total": ledger_total,
        "difference": difference,
        "ties": difference == 0 and not unmatched_expenses and not unmatched_ledger,
        "expenses_total": recorded_total, "expense_count": len(expenses),
        "matched": matched, "unmatched_expenses": unmatched_expenses,
        "unmatched_ledger_lines": unmatched_ledger,
    }


def _key(line):
    return line["posting_id"], line["split_index"]


def ledger_tie_out(store, vehicle_id, year, postings=None, *, strict=False):
    """Reconcile saved actual expenses to postings by account, date and amount.

    Differences are reported, never plugged. With strict=True a mismatch raises
    VehicleTieOutError carrying the report. With postings=None the company's saved
    postings are used.
    """
    state = _raw_state(store)
    vid = _identifier(vehicle_id, "vehicle_id")
    year_value = _year(year)
    report = _tie_out(store, state, vid, year_value, postings)
    if strict and not report["ties"]:
        raise VehicleTieOutError(
            f"actual expenses for {vid} {year_value} do not tie to postings: difference "
            f"{report['difference']}; {len(report['unmatched_expenses'])} unmatched expense(s), "
            f"{len(report['unmatched_ledger_lines'])} unmatched posted line(s).", report)
    return report


# --- CSV and PDF exports --------------------------------------------------------------

def report_csv(report):
    """CSV text for an annual report, including every trip, evidence ID and SHA-256."""
    buffer = StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["section", "field", "value"])
    for field in ("vehicle_id", "description", "year"):
        writer.writerow(["summary", field, report[field]])
    for field in ("odometer_start", "odometer_end", "total_miles", "business_miles", "business_use_pct",
                  "rate", "rate_source", "mileage_amount", "actual_expenses_total", "actual_amount",
                  "claimed_method"):
        writer.writerow(["summary", field, "" if report.get(field) is None else report[field]])
    writer.writerow(["summary", "evidence_ids", ";".join(report["evidence_ids"])])
    writer.writerow(["summary", "disclaimer",
                     "Prepared from saved records; evidence hashes verified. Not an official tax form."])
    writer.writerow([])
    writer.writerow(["trips", "trip_id", "trip_date", "purpose", "miles", "odometer_start",
                     "odometer_end", "evidence_ids", "evidence_sha256"])
    for trip in report["trips"]:
        evidence = trip.get("evidence", ())
        writer.writerow(["trip", trip["trip_id"], trip["trip_date"], trip["purpose"], trip["miles"],
                         trip["odometer_start"], trip["odometer_end"],
                         ";".join(e["evidence_id"] for e in evidence),
                         ";".join(e["sha256"] for e in evidence)])
    writer.writerow(["totals", "all_trips", "", "", report["total_miles"], "", "",
                     str(len(report["evidence_ids"])), ""])
    writer.writerow(["totals", "business", "", "", report["business_miles"], "", "", "", ""])
    writer.writerow(["totals", "business_use_percent", "", "", report["business_use_pct"], "", "", "", ""])
    writer.writerow([])
    writer.writerow(["evidence", "evidence_id", "trip_id", "vehicle_id", "year", "kind", "file_name",
                     "sha256", "size"])
    for item in list(report.get("year_evidence", ())) + [
            e for trip in report["trips"] for e in trip.get("evidence", ())]:
        writer.writerow(["evidence", item["evidence_id"], item.get("trip_id") or "",
                         item.get("vehicle_id") or "", item.get("year") or "", item["kind"],
                         item["file_name"], item["sha256"], item["size"]])
    return buffer.getvalue()


def write_report_csv(path, report):
    target = Path(path)
    target.write_text(report_csv(report), encoding="utf-8", newline="")
    return str(target)


def report_pdf(report):
    """PDF bytes for an annual report, including per-trip evidence and totals."""
    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import letter
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.lib.units import inch
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
        from xml.sax.saxutils import escape
    except ImportError as error:
        raise VehicleRecordError("PDF output needs the reportlab package.") from error
    styles = getSampleStyleSheet()
    small = styles["Normal"].clone("VehicleSmall")
    small.fontSize, small.leading = 7, 9
    tiny = styles["Normal"].clone("VehicleTiny")
    tiny.fontSize, tiny.leading = 6.2, 8

    def cell(value, style=None):
        return Paragraph(escape(str(value)), style or small)

    story = [
        Paragraph(escape(f"Annual vehicle business-use report: {report['vehicle_id']} ({report['year']})"),
                  styles["Title"]),
        Paragraph("Prepared from saved records. Every linked evidence hash was verified. "
                  "Not an official tax form; the mileage rate and its source are supplied by the user.",
                  styles["Normal"]),
        Spacer(1, 8),
    ]
    meta = [
        ["Vehicle", report["vehicle_id"]],
        ["Description", report["description"]],
        ["Year", report["year"]],
        ["Odometer start / end", f"{report['odometer_start']} / {report['odometer_end']}"],
        ["Total miles (odometer)", report["total_miles"]],
        ["Business miles", report["business_miles"]],
        ["Business use %", report["business_use_pct"]],
        ["Mileage rate / source", f"{report['rate']} / {report['rate_source']}"],
        ["Mileage method amount", report["mileage_amount"]],
        ["Actual expenses recorded", report["actual_expenses_total"]],
        ["Actual-expense method amount", report["actual_amount"]],
        ["Claimed method", report["claimed_method"] or "not claimed"],
        ["Evidence records", ", ".join(report["evidence_ids"]) or "none"],
    ]
    meta_table = Table([[cell(k, styles["Normal"]), cell(v, styles["Normal"])] for k, v in meta],
                       colWidths=[2.1 * inch, 5.2 * inch], hAlign="LEFT")
    meta_table.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.4, colors.grey), ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("BACKGROUND", (0, 0), (0, -1), colors.whitesmoke),
    ]))
    story += [meta_table, Spacer(1, 10), Paragraph("Trips and per-trip evidence", styles["Heading3"])]
    trip_rows = [[cell("Trip", tiny), cell("Date", tiny), cell("Purpose", tiny), cell("Miles", tiny),
                  cell("Odometer", tiny), cell("Evidence IDs", tiny), cell("Evidence files (SHA-256)", tiny)]]
    for trip in report["trips"]:
        evidence = trip.get("evidence", ())
        ids = "\n".join(e["evidence_id"] for e in evidence) or "MISSING"
        hashes = "\n".join(f"{e['file_name']} ({e['sha256']})" for e in evidence) or "MISSING"
        trip_rows.append([cell(trip["trip_id"], tiny), cell(trip["trip_date"], tiny),
                          cell(trip["purpose"], tiny), cell(trip["miles"], tiny),
                          cell(f"{trip['odometer_start']}-{trip['odometer_end']}", tiny),
                          cell(ids, tiny), cell(hashes, tiny)])
    trip_rows.append([cell("TOTALS", tiny), "", "", cell(report["business_miles"], tiny),
                      cell(f"all {report['total_miles']}", tiny),
                      cell(f"business use {report['business_use_pct']}%", tiny), ""])
    trip_table = Table(trip_rows, colWidths=[0.65 * inch, 0.75 * inch, 0.7 * inch, 0.55 * inch,
                                             0.95 * inch, 1.45 * inch, 2.25 * inch], hAlign="LEFT",
                       repeatRows=1)
    trip_table.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.35, colors.grey), ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
    ]))
    story += [trip_table, Spacer(1, 10), Paragraph("Evidence linked to this vehicle-year", styles["Heading3"])]
    evidence_items = list(report.get("year_evidence", ())) + [
        e for trip in report["trips"] for e in trip.get("evidence", ())]
    evidence_rows = [[cell("Evidence ID", tiny), cell("Trip", tiny), cell("Kind", tiny),
                      cell("File", tiny), cell("SHA-256", tiny), cell("Size", tiny)]]
    for item in evidence_items:
        evidence_rows.append([cell(item["evidence_id"], tiny), cell(item.get("trip_id") or "vehicle-year", tiny),
                              cell(item["kind"], tiny), cell(item["file_name"], tiny),
                              cell(item["sha256"], tiny), cell(item["size"], tiny)])
    if len(evidence_rows) == 1:
        evidence_rows.append([cell("No evidence records.", tiny), "", "", "", "", ""])
    evidence_table = Table(evidence_rows, colWidths=[0.95 * inch, 0.9 * inch, 0.85 * inch, 1.15 * inch,
                                                     2.85 * inch, 0.6 * inch], hAlign="LEFT", repeatRows=1)
    evidence_table.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.35, colors.grey), ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
    ]))
    story += [evidence_table, Spacer(1, 8)]
    story.append(Paragraph(
        "Mileage and actual-expense methods are alternatives for one vehicle-year. "
        "This report does not post a reimbursement or claim either method.", styles["Normal"]))
    if report.get("claim"):
        claim = report["claim"]
        story.append(Paragraph(
            f"Saved claim: {claim['claim_id']} uses {claim['method']} for {claim['amount']}. "
            f"Source: {claim['source']}.", styles["Normal"]))
    buffer = BytesIO()
    document = SimpleDocTemplate(buffer, pagesize=letter, leftMargin=0.6 * inch, rightMargin=0.6 * inch,
                                 topMargin=0.6 * inch, bottomMargin=0.6 * inch,
                                 title=f"Vehicle business-use report {report['vehicle_id']} {report['year']}")
    document.build(story)
    return buffer.getvalue()


def write_report_pdf(path, report):
    target = Path(path)
    target.write_bytes(report_pdf(report))
    return str(target)


def export_annual_report(store, vehicle_id, year, odometer_start, odometer_end, rate, rate_source, *,
                         fmt="csv", path=None, require_evidence=True):
    """Export a CSV or PDF annual report. Returns bytes/text, or the written path."""
    if fmt not in ("csv", "pdf"):
        raise VehicleRecordError("format must be csv or pdf.")
    security.permit(store.path, "export")
    report = annual_report(store, vehicle_id, year, odometer_start, odometer_end, rate, rate_source,
                           require_evidence=require_evidence)
    if fmt == "csv":
        if path is None:
            return report_csv(report)
        return write_report_csv(path, report)
    if path is None:
        return report_pdf(report)
    return write_report_pdf(path, report)
