"""HR employee directory and paid-time-off (PTO) ledger: records group "hr".

Records only. This directory is separate from payroll tax records: it stores contact details
and a simple PTO ledger (accrual adds hours, used subtracts hours, adjustment can add or
subtract). Nothing here posts to the ledger or computes pay or tax. Every refusal raises
HrError with one short sentence and writes nothing. Hours are exact decimals with at most
two decimal places; a PTO balance never goes below zero.
"""
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from uuid import uuid4

from aera.company_records import load_state, update_group

GROUP = "hr"
STATUSES = ("active", "inactive")
KINDS = ("accrual", "used", "adjustment")
_EMPLOYEE_FIELDS = ("employee_id", "name", "role", "start_date", "end_date", "email", "phone",
                    "status", "note")
_PTO_FIELDS = ("pto_id", "employee_id", "date", "kind", "hours", "note")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE = re.compile(r"^[0-9+()\-. ]{7,30}$")
CENT = Decimal("0.01")


class HrError(ValueError):
    """Refused with a reason. Nothing was written when this is raised."""


def _text(value, label, limit=200, *, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise HrError(f"{label} must be text. Nothing was saved.")
    text = value.strip()
    if required and not text:
        raise HrError(f"{label} is required. Nothing was saved.")
    if len(text) > limit:
        raise HrError(f"{label} must be at most {limit} characters. Nothing was saved.")
    return text


def _email(value):
    text = _text(value, "Email", 200)
    if text and not _EMAIL.match(text):
        raise HrError("Email does not look like an address. Nothing was saved.")
    return text


def _phone(value):
    text = _text(value, "Phone", 30)
    if text and not _PHONE.match(text):
        raise HrError("Phone may contain only digits and + ( ) - . and spaces. Nothing was saved.")
    return text


def _iso(value, label):
    if not isinstance(value, str):
        raise HrError(f"{label} must be an ISO date (YYYY-MM-DD). Nothing was saved.")
    try:
        return date.fromisoformat(value.strip()).isoformat()
    except ValueError:
        raise HrError(f"{label} must be an ISO date (YYYY-MM-DD). Nothing was saved.") from None


def _status(value):
    text = _text(value, "Status", 20, required=True).lower()
    if text not in STATUSES:
        raise HrError("Status must be active or inactive. Nothing was saved.")
    return text


def _hours(value, kind):
    if isinstance(value, bool):
        raise HrError("Hours must be a number with at most two decimal places. Nothing was saved.")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise HrError("Hours must be a number with at most two decimal places. Nothing was saved.") from None
    if not number.is_finite() or number.as_tuple().exponent < -2:
        raise HrError("Hours must be a number with at most two decimal places. Nothing was saved.")
    if number == 0:
        raise HrError("Hours must not be zero. Nothing was saved.")
    if kind == "accrual" and number < 0:
        raise HrError("Hours for an accrual entry must be positive. Nothing was saved.")
    number = number.quantize(CENT)
    if kind == "used":
        number = -abs(number)  # a used entry is stored negative; an input magnitude is accepted
    return number


def make_employee(fields, employee_id=None):
    """Validate one employee record from a fields dict (or a saved record)."""
    if not isinstance(fields, dict):
        raise HrError("An employee record must be an object. Nothing was saved.")
    start = _iso(fields.get("start_date"), "Start date")
    end = _text(fields.get("end_date"), "End date", 40)
    if end:
        end = _iso(end, "End date")
        if end < start:
            raise HrError("End date cannot be before start date. Nothing was saved.")
    return {
        "employee_id": employee_id or str(uuid4().hex),
        "name": _text(fields.get("name"), "Name", 200, required=True),
        "role": _text(fields.get("role"), "Role", 120),
        "start_date": start,
        "end_date": end,
        "email": _email(fields.get("email")),
        "phone": _phone(fields.get("phone")),
        "status": _status(fields.get("status")),
        "note": _text(fields.get("note"), "Note", 300),
    }


def make_pto(fields, pto_id=None):
    """Validate one PTO entry. Hours are stored signed: accrual adds, used subtracts, adjustment signed."""
    if not isinstance(fields, dict):
        raise HrError("A PTO entry must be an object. Nothing was saved.")
    kind = _text(fields.get("kind"), "Kind", 20, required=True).lower()
    if kind not in KINDS:
        raise HrError("Kind must be accrual, used or adjustment. Nothing was saved.")
    return {
        "pto_id": pto_id or str(uuid4().hex),
        "employee_id": _text(fields.get("employee_id"), "Employee", 128, required=True),
        "date": _iso(fields.get("date"), "Date"),
        "kind": kind,
        "hours": _hours(fields.get("hours"), kind),
        "note": _text(fields.get("note"), "Note", 300),
    }


def _encode_pto(record):
    item = dict(record)
    item["hours"] = format(record["hours"], "f")
    return item


def _decode_employee(raw):
    if not isinstance(raw, dict) or set(raw) != set(_EMPLOYEE_FIELDS):
        raise HrError("A saved employee has missing or unknown fields.")
    record = make_employee(raw, raw.get("employee_id"))
    if record != raw or not record["employee_id"]:
        raise HrError("A saved employee is not normalized.")
    return record


def _decode_pto(raw, employee_ids):
    if not isinstance(raw, dict) or set(raw) != set(_PTO_FIELDS):
        raise HrError("A saved PTO entry has missing or unknown fields.")
    if not isinstance(raw.get("hours"), str):
        raise HrError("A saved PTO entry has hours that are not text.")
    if not isinstance(raw.get("pto_id"), str) or not raw.get("pto_id"):
        raise HrError("A saved PTO entry has no id.")
    record = make_pto(raw, raw.get("pto_id"))
    if record["employee_id"] not in employee_ids:
        raise HrError("A saved PTO entry refers to an employee who does not exist.")
    if _encode_pto(record) != raw:
        raise HrError("A saved PTO entry is not normalized.")
    return record


def _raw_state(store):
    raw = load_state(store).get(GROUP)
    if raw is None:
        return {"employees": [], "pto": []}
    if not isinstance(raw, dict) or set(raw) != {"employees", "pto"}:
        raise HrError("Saved HR records have an unexpected shape.")
    if not isinstance(raw["employees"], list) or not isinstance(raw["pto"], list):
        raise HrError("Saved HR records have an unexpected shape.")
    return raw


def _state(store):
    raw = _raw_state(store)
    employees = []
    seen = set()
    for item in raw["employees"]:
        record = _decode_employee(item)
        if record["employee_id"] in seen:
            raise HrError("Saved employees contain a duplicate id.")
        seen.add(record["employee_id"])
        employees.append(record)
    pto = []
    seen_pto = set()
    for item in raw["pto"]:
        record = _decode_pto(item, seen)
        if record["pto_id"] in seen_pto:
            raise HrError("Saved PTO entries contain a duplicate id.")
        seen_pto.add(record["pto_id"])
        pto.append(record)
    return {"employees": employees, "pto": pto}


def _save(store, state):
    encoded = {"employees": [dict(e) for e in state["employees"]],
               "pto": [_encode_pto(p) for p in state["pto"]]}
    update_group(store, GROUP, lambda: {"employees": [], "pto": []}, lambda _old: (encoded, None))


def _employee(state, employee_id):
    record = next((e for e in state["employees"] if e["employee_id"] == employee_id), None)
    if record is None:
        raise HrError(f"No saved employee with id {employee_id!r}. Nothing was changed.")
    return record


def _ordered_pto(entries):
    """PTO entries in date order, saved order kept for equal dates."""
    return [entry for _, entry in sorted(enumerate(entries), key=lambda pair: (pair[1]["date"], pair[0]))]


def _check_balance(entries):
    """Refuse when any running balance in date order goes below zero."""
    running = Decimal("0.00")
    for entry in _ordered_pto(entries):
        running += entry["hours"]
        if running < 0:
            raise HrError("This PTO entry would take the balance below zero. Nothing was saved.")
    return running


def list_employees(store):
    """Saved employees in saved order."""
    return list(_state(store)["employees"])


def add_employee(store, fields):
    """Add one employee and return it."""
    record = make_employee(fields)
    state = _state(store)
    if any(e["employee_id"] == record["employee_id"] for e in state["employees"]):
        raise HrError("An employee with that id already exists. Nothing was saved.")
    state["employees"].append(record)
    _save(store, state)
    return record


def update_employee(store, employee_id, fields):
    """Replace one employee's details (the id cannot change). Returns the record."""
    state = _state(store)
    _employee(state, employee_id)
    record = make_employee(fields, employee_id)
    state["employees"] = [record if e["employee_id"] == employee_id else e for e in state["employees"]]
    _save(store, state)
    return record


def set_employee_status(store, employee_id, status):
    """Set one employee active or inactive. Returns the record."""
    state = _state(store)
    record = dict(_employee(state, employee_id))
    record["status"] = _status(status)
    state["employees"] = [record if e["employee_id"] == employee_id else e for e in state["employees"]]
    _save(store, state)
    return record


def remove_employee(store, employee_id):
    """Remove one employee who has no PTO entries."""
    state = _state(store)
    _employee(state, employee_id)
    if any(p["employee_id"] == employee_id for p in state["pto"]):
        raise HrError("This employee has PTO entries. Remove them first. Nothing was removed.")
    state["employees"] = [e for e in state["employees"] if e["employee_id"] != employee_id]
    _save(store, state)
    return state["employees"]


def list_pto(store, employee_id=None):
    """Saved PTO entries in saved order, optionally for one employee."""
    pto = _state(store)["pto"]
    if employee_id is None:
        return list(pto)
    return [entry for entry in pto if entry["employee_id"] == employee_id]


def add_pto(store, fields):
    """Add one PTO entry for an existing employee. A used entry that takes the balance below zero is refused."""
    state = _state(store)
    record = make_pto(fields)
    _employee(state, record["employee_id"])
    _check_balance(state["pto"] + [record])
    state["pto"].append(record)
    _save(store, state)
    return record


def remove_pto(store, pto_id):
    """Remove one PTO entry when the remaining entries still have no negative balance."""
    state = _state(store)
    target = next((p for p in state["pto"] if p["pto_id"] == pto_id), None)
    if target is None:
        raise HrError(f"No saved PTO entry with id {pto_id!r}. Nothing was removed.")
    kept = [p for p in state["pto"] if p["pto_id"] != pto_id]
    _check_balance(kept)
    state["pto"] = kept
    _save(store, state)
    return kept


def pto_totals(entries):
    """Accrued, used, adjusted and balance totals for a list of PTO entries. Exact decimals."""
    accrued = sum((e["hours"] for e in entries if e["kind"] == "accrual"), Decimal("0.00"))
    used = -sum((e["hours"] for e in entries if e["kind"] == "used"), Decimal("0.00"))
    adjusted = sum((e["hours"] for e in entries if e["kind"] == "adjustment"), Decimal("0.00"))
    return {"accrued": accrued, "used": used, "adjusted": adjusted, "balance": accrued + adjusted - used}


def pto_balance(store, employee_id):
    """Current PTO balance in hours for one saved employee."""
    state = _state(store)
    _employee(state, employee_id)
    entries = [p for p in state["pto"] if p["employee_id"] == employee_id]
    return pto_totals(entries)["balance"]


def pto_summary(store, employee_id=None):
    """PTO totals per employee sorted by name. With employee_id only that employee is listed."""
    state = _state(store)
    employees = state["employees"]
    if employee_id is not None:
        employees = [_employee(state, employee_id)]
    rows = []
    for employee in employees:
        entries = [p for p in state["pto"] if p["employee_id"] == employee["employee_id"]]
        totals = pto_totals(entries)
        rows.append({"employee_id": employee["employee_id"], "name": employee["name"],
                     "status": employee["status"], "accrued": totals["accrued"], "used": totals["used"],
                     "adjusted": totals["adjusted"], "balance": totals["balance"]})
    rows.sort(key=lambda row: (row["name"].casefold(), row["employee_id"]))
    return rows
