"""Billable time entries saved in the company file (records group "time_tracking").

Each entry records a date, person, optional customer, description, hours and rate. For a billable
entry the amount is hours times rate rounded half up to cents; a non-billable entry has amount
0.00. Billable entries need a customer that exists in the parties group.

"Invoicing unbilled time" creates a real saved invoice through aera.party_book.create_document
with one line per unbilled billable entry, then marks those entries with the new invoice id. It
never posts to the ledger: the invoice is a saved record like any other invoice and is posted
from the invoices screen. No tax value is invented here.
"""
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from uuid import uuid4

from aera import party_book
from aera.company_records import load_state, update_group
from aera.party_book import RecordError

GROUP = "time_tracking"
FIELDS = ("date", "person", "customer_id", "description", "hours", "rate", "billable")
SAVED_FIELDS = ("entry_id", "date", "person", "customer_id", "description", "hours", "rate", "amount",
                "billable", "billed_invoice_id")
MAX_HOURS = Decimal("24")
_CENT = Decimal("0.01")


class TimeError(ValueError):
    """Refused with a reason. Nothing was written when this is raised."""


def _hours(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise TimeError("Hours must be a number. Nothing was saved.")
    try:
        number = Decimal(str(value).strip())
    except InvalidOperation:
        raise TimeError("Hours must be a number. Nothing was saved.") from None
    if not number.is_finite():
        raise TimeError("Hours must be finite. Nothing was saved.")
    if number <= 0:
        raise TimeError("Hours must be more than zero. Nothing was saved.")
    if number > MAX_HOURS:
        raise TimeError("Hours cannot be more than 24 for one entry. Nothing was saved.")
    if number.as_tuple().exponent < -2:
        raise TimeError("Hours can have at most two decimal places. Nothing was saved.")
    return number


def _rate(value):
    if value is None or (isinstance(value, str) and not value.strip()):
        return Decimal("0.00")
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise TimeError("Rate must be a number. Nothing was saved.")
    try:
        number = Decimal(str(value).strip())
    except InvalidOperation:
        raise TimeError("Rate must be a number. Nothing was saved.") from None
    if not number.is_finite():
        raise TimeError("Rate must be finite. Nothing was saved.")
    if number < 0:
        raise TimeError("Rate cannot be negative. Nothing was saved.")
    if number.as_tuple().exponent < -2:
        raise TimeError("Rate can have at most two decimal places. Nothing was saved.")
    return number.quantize(_CENT)


def _text(value, label, limit, *, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise TimeError(f"{label} must be text. Nothing was saved.")
    clean = value.strip()
    if required and not clean:
        raise TimeError(f"{label} is required. Nothing was saved.")
    if len(clean) > limit:
        raise TimeError(f"{label} must be at most {limit} characters. Nothing was saved.")
    return clean


def _iso_date(value):
    if not isinstance(value, str) or not value.strip():
        raise TimeError("Date must be an ISO date (YYYY-MM-DD). Nothing was saved.")
    try:
        return date.fromisoformat(value.strip()).isoformat()
    except ValueError:
        raise TimeError("Date must be an ISO date (YYYY-MM-DD). Nothing was saved.") from None


def _falseish(value, label):
    if not isinstance(value, bool):
        raise TimeError(f"{label} must be true or false. Nothing was saved.")
    return value


def _hours_text(number):
    return format(number.normalize(), "f")


def _money_text(number):
    rounded = Decimal(number).quantize(_CENT, rounding=ROUND_HALF_UP)
    if rounded == 0:
        rounded = Decimal("0.00")
    return f"{rounded:.2f}"


def _amount_decimal(hours, rate, billable):
    if not billable:
        return Decimal("0.00")
    return (Decimal(hours) * Decimal(rate)).quantize(_CENT, rounding=ROUND_HALF_UP)


def _customer(store, customer_id):
    """Check that customer_id is a saved customer in the parties group. Blank stays blank."""
    if not customer_id:
        return ""
    try:
        parties = party_book.list_parties(store)
    except RecordError as error:
        raise TimeError(f"Customers cannot be read: {error}") from None
    match = next((party for party in parties if party.get("id") == customer_id), None)
    if match is None or match.get("kind") != "customer":
        raise TimeError("Choose a customer that exists in this company. Nothing was saved.")
    return customer_id


def _build(store, fields, entry_id=None, billed_invoice_id=""):
    if not isinstance(fields, dict):
        raise TimeError("Time entry fields are missing. Nothing was saved.")
    unknown = set(fields) - set(FIELDS)
    if unknown:
        raise TimeError(f"Unknown time entry field: {', '.join(sorted(unknown))}. Nothing was saved.")
    clean_date = _iso_date(fields.get("date"))
    person = _text(fields.get("person"), "Person", 120, required=True)
    description = _text(fields.get("description"), "Description", 300, required=True)
    billable = _falseish(fields.get("billable", False), "Billable")
    customer_id = _customer(store, _text(fields.get("customer_id"), "Customer", 128))
    if billable and not customer_id:
        raise TimeError("A billable entry needs a customer. Nothing was saved.")
    hours = _hours(fields.get("hours"))
    rate = _rate(fields.get("rate"))
    amount = _amount_decimal(hours, rate, billable)
    return {
        "entry_id": entry_id or uuid4().hex,
        "date": clean_date,
        "person": person,
        "customer_id": customer_id,
        "description": description,
        "hours": _hours_text(hours),
        "rate": f"{rate:.2f}",
        "amount": f"{amount:.2f}",
        "billable": billable,
        "billed_invoice_id": billed_invoice_id,
    }


def _validate_saved(raw):
    """Validate one saved entry exactly as stored. A damaged record is refused, never repaired."""
    if not isinstance(raw, dict) or set(raw) != set(SAVED_FIELDS):
        raise TimeError("a saved time entry has missing or unknown fields")
    if not isinstance(raw["entry_id"], str) or not raw["entry_id"].strip() or len(raw["entry_id"]) > 128:
        raise TimeError("a saved time entry has an invalid id")
    try:
        clean_date = _iso_date(raw["date"])
        person = _text(raw["person"], "Person", 120, required=True)
        description = _text(raw["description"], "Description", 300, required=True)
        billable = _falseish(raw["billable"], "Billable")
        customer_id = _text(raw["customer_id"], "Customer", 128)
        hours = _hours(raw["hours"])
        rate = _rate(raw["rate"])
        if not isinstance(raw["billed_invoice_id"], str) or len(raw["billed_invoice_id"]) > 128:
            raise TimeError("a saved time entry has an invalid billed invoice id")
        if not isinstance(raw["amount"], str):
            raise TimeError("a saved time entry has an invalid amount")
        try:
            stored_amount = Decimal(raw["amount"])
        except InvalidOperation:
            raise TimeError("a saved time entry has an invalid amount") from None
        expected = _amount_decimal(hours, rate, billable)
        if not stored_amount.is_finite() or stored_amount.quantize(_CENT) != expected:
            raise TimeError("a saved time entry amount does not match its hours and rate")
    except TimeError as error:
        raise TimeError(f"saved time entry is invalid: {error}") from None
    if billable and not customer_id:
        raise TimeError("saved time entry is invalid: a billable entry needs a customer")
    return {
        "entry_id": raw["entry_id"].strip(),
        "date": clean_date,
        "person": person,
        "customer_id": customer_id,
        "description": description,
        "hours": _hours_text(hours),
        "rate": f"{rate:.2f}",
        "amount": f"{expected:.2f}",
        "billable": billable,
        "billed_invoice_id": raw["billed_invoice_id"],
    }


def _load(store):
    raw = load_state(store).get(GROUP, [])
    if not isinstance(raw, list):
        raise TimeError("saved time entries are not a list")
    entries = [_validate_saved(item) for item in raw]
    if len({entry["entry_id"] for entry in entries}) != len(entries):
        raise TimeError("saved time entries contain a duplicate id")
    return entries


def list_entries(store, customer_id=None, unbilled_only=False):
    """Saved entries in saved order, optionally for one customer and only billable unbilled ones."""
    entries = _load(store)
    if customer_id is not None:
        entries = [entry for entry in entries if entry["customer_id"] == customer_id]
    if unbilled_only:
        entries = [entry for entry in entries if entry["billable"] and not entry["billed_invoice_id"]]
    return entries


def create_entry(store, fields):
    """Validate and save one time entry. Returns the saved entry."""
    entry = _build(store, fields)

    def mutate(current):
        if not isinstance(current, list):
            raise TimeError("saved time entries are not a list")
        return current + [entry], entry

    return update_group(store, GROUP, list, mutate)


def delete_entry(store, entry_id):
    """Remove one unbilled entry. A billed entry cannot be deleted."""
    if not isinstance(entry_id, str) or not entry_id:
        raise TimeError("Choose a time entry first. Nothing was removed.")
    entries = _load(store)
    match = next((entry for entry in entries if entry["entry_id"] == entry_id), None)
    if match is None:
        raise TimeError(f"No saved time entry with id {entry_id!r}. Nothing was removed.")
    if match["billed_invoice_id"]:
        raise TimeError(f"Entry {entry_id} is on invoice {match['billed_invoice_id']} and cannot be deleted.")
    kept = [entry for entry in entries if entry["entry_id"] != entry_id]
    update_group(store, GROUP, list, lambda _current: (kept, None))
    return match


def unbilled_summary(store, customer_id=None):
    """Unbilled billable totals per customer: {customer_id: {"count": int, "total": Decimal}}."""
    summary = {}
    for entry in list_entries(store, customer_id=customer_id, unbilled_only=True):
        key = entry["customer_id"]
        bucket = summary.setdefault(key, {"count": 0, "total": Decimal("0.00")})
        bucket["count"] += 1
        bucket["total"] += Decimal(entry["amount"])
    return summary


def lines_for(entries):
    """Invoice lines for unbilled billable entries, oldest date first: [(label, amount text), ...]."""
    chosen = [entry for entry in entries if entry.get("billable") and not entry.get("billed_invoice_id")]
    chosen.sort(key=lambda entry: (entry["date"], entry["entry_id"]))
    return [(f"{entry['date']} {entry['person']}: {entry['description']}", _money_text(Decimal(entry["amount"])))
            for entry in chosen]


def invoice_unbilled_time(store, customer_id, posted_on, *, service=None, terms=None, due_on=None):
    """Create one saved invoice from all unbilled billable entries of a customer and mark them billed.

    The invoice is created through aera.party_book.create_document; it is NOT posted to the ledger.
    service is accepted for symmetry with posting callers and is not used here. Returns the new
    invoice id (its number, e.g. INV-0001). A refusal writes nothing.
    """
    if not customer_id or not isinstance(customer_id, str):
        raise TimeError("Choose a customer to invoice. Nothing was saved.")
    _customer(store, customer_id)
    _iso_date(posted_on)
    entries = list_entries(store, customer_id=customer_id, unbilled_only=True)
    if not entries:
        raise TimeError("No unbilled billable time for this customer. Nothing was created.")
    lines = lines_for(entries)
    total = sum((Decimal(amount) for _label, amount in lines), Decimal("0.00"))
    if total <= 0:
        raise TimeError("The unbilled time adds up to 0.00, so no invoice was created.")
    try:
        invoice_id = party_book.create_document(store, "AR", customer_id, _money_text(total),
                                                str(posted_on).strip(), terms=terms, due_on=due_on, lines=lines)
    except RecordError as error:
        raise TimeError(f"{error}. Nothing was saved.") from None
    ids = {entry["entry_id"] for entry in entries}

    def mark(current):
        if not isinstance(current, list):
            raise TimeError("saved time entries are not a list")
        updated = []
        for raw in current:
            entry = _validate_saved(raw)
            if entry["entry_id"] in ids:
                if entry["billed_invoice_id"]:
                    raise TimeError("time entry changed while invoicing")
                entry = dict(entry, billed_invoice_id=invoice_id)
            updated.append(entry)
        return updated, None

    try:
        update_group(store, GROUP, list, mark)
    except Exception as error:  # the invoice exists; say so clearly and never hide it
        raise TimeError(f"Invoice {invoice_id} was created, but the time entries were not marked billed: "
                        f"{error}") from None
    return invoice_id
