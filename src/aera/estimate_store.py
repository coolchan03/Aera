"""Estimates (quotes) saved in records group "estimates". Records only; nothing posts.

An estimate holds a customer, dates, optional terms and lines. Converting an open estimate calls
aera.party_book.create_document to make one saved invoice in the receivables book; the estimate is
then marked converted and keeps the invoice id. No tax is calculated on estimates.
"""
from datetime import date
from decimal import Decimal, InvalidOperation
from uuid import uuid4

from aera import party_book
from aera.company_records import load_state, update_group

GROUP = "estimates"
STATUSES = ("open", "converted", "refused", "expired")
USER_STATUSES = ("open", "refused", "expired")
FIELDS = ("estimate_id", "number", "customer_id", "date", "expiry_date", "terms", "lines", "total", "note",
          "status", "invoice_id")
PREFIX = "EST"
CENT = Decimal("0.01")


class EstimateStoreError(ValueError):
    """Refused with a reason. Nothing was written when this is raised."""


def _text(value, label, limit=200, *, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise EstimateStoreError(f"{label} must be text.")
    text = value.strip()
    if required and not text:
        raise EstimateStoreError(f"{label} is required.")
    if len(text) > limit:
        raise EstimateStoreError(f"{label} must be at most {limit} characters.")
    return text


def _iso(value, label, *, required=True):
    text = "" if value is None else value
    if not isinstance(text, str):
        raise EstimateStoreError(f"{label} must be an ISO date (YYYY-MM-DD).")
    text = text.strip()
    if not text:
        if required:
            raise EstimateStoreError(f"{label} is required.")
        return ""
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise EstimateStoreError(f"{label} must be an ISO date (YYYY-MM-DD).") from None


def _amount(value, label):
    if isinstance(value, bool):
        raise EstimateStoreError(f"{label} must be a number from zero with at most two decimal places.")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise EstimateStoreError(f"{label} must be a number from zero with at most two decimal places.") from None
    if not number.is_finite() or number < 0:
        raise EstimateStoreError(f"{label} must be a number from zero with at most two decimal places.")
    if number.as_tuple().exponent < -2:
        raise EstimateStoreError(f"{label} must be a number from zero with at most two decimal places.")
    return number.quantize(CENT)


def _lines(raw):
    if not isinstance(raw, (list, tuple)) or not raw:
        raise EstimateStoreError("Add at least one line to the estimate.")
    if len(raw) > 50:
        raise EstimateStoreError("An estimate can have at most 50 lines.")
    lines = []
    total = Decimal("0.00")
    for entry in raw:
        if not isinstance(entry, (list, tuple, dict)):
            raise EstimateStoreError("Each line needs a description and an amount.")
        if isinstance(entry, dict):
            if set(entry) != {"description", "amount"}:
                raise EstimateStoreError("Each line needs a description and an amount.")
            description, amount = entry["description"], entry["amount"]
        else:
            if len(entry) != 2:
                raise EstimateStoreError("Each line needs a description and an amount.")
            description, amount = entry
        clean = _text(description, "Line description", 200, required=True)
        money = _amount(amount, f"Amount for {clean!r}")
        lines.append({"description": clean, "amount": format(money, "f")})
        total += money
    return lines, total.quantize(CENT)


def _number(next_number):
    return f"{PREFIX}-{next_number:04d}"


def _highest_number(records):
    highest = 0
    for record in records:
        number = record["number"]
        if number.startswith(PREFIX + "-") and number[len(PREFIX) + 1:].isdigit():
            highest = max(highest, int(number[len(PREFIX) + 1:]))
    return highest


def _customers(store):
    return [party for party in party_book.list_parties(store) if party["kind"] == "customer"]


def _customer_id(store, value):
    customer_id = _text(value, "Customer", 128, required=True)
    if not any(party["id"] == customer_id for party in _customers(store)):
        raise EstimateStoreError("Choose a customer that exists in this company.")
    return customer_id


def make_estimate(store, fields, estimate_id=None, number=None):
    """Validate inputs and return one normalized estimate record (not saved)."""
    if not isinstance(fields, dict):
        raise EstimateStoreError("Estimate fields must be an object.")
    status = fields.get("status", "open")
    if status not in STATUSES:
        raise EstimateStoreError(f"Status must be one of: {', '.join(STATUSES)}.")
    invoice_id = _text(fields.get("invoice_id"), "Invoice id", 128)
    if status == "converted" and not invoice_id:
        raise EstimateStoreError("A converted estimate needs an invoice id.")
    if status != "converted" and invoice_id:
        raise EstimateStoreError("Only a converted estimate can have an invoice id.")
    posted = _iso(fields.get("date"), "Date")
    expiry = _iso(fields.get("expiry_date"), "Expiry date", required=False)
    if expiry and expiry < posted:
        raise EstimateStoreError("Expiry date cannot be before the estimate date.")
    lines, total = _lines(fields.get("lines"))
    if fields.get("total") not in (None, ""):
        supplied = _amount(fields.get("total"), "Total")
        if supplied != total:
            raise EstimateStoreError(f"Total {supplied} does not match the line sum {total}.")
    clean_number = number
    if clean_number is not None:
        clean_number = _text(clean_number, "Estimate number", 40, required=True)
        if not clean_number.startswith(PREFIX + "-") or not clean_number[len(PREFIX) + 1:].isdigit():
            raise EstimateStoreError(f"Estimate number must look like {PREFIX}-0001.")
    record_id = estimate_id or str(uuid4().hex)
    return {"estimate_id": record_id, "number": clean_number, "customer_id": _customer_id(store, fields.get("customer_id")),
            "date": posted, "expiry_date": expiry, "terms": _text(fields.get("terms"), "Terms", 100),
            "lines": lines, "total": format(total, "f"), "note": _text(fields.get("note"), "Note", 500),
            "status": status, "invoice_id": invoice_id}


# The customer check needs the store, so saved decoding is done in _load with the store's parties.
def _read(store):
    """(saved records, next number counter) from the records group. Old shapes load with a derived counter."""
    raw = load_state(store).get(GROUP)
    if raw is None:
        return [], 1
    next_number = None
    if isinstance(raw, dict):
        if set(raw) - {"estimates", "next_number"} or "estimates" not in raw:
            raise EstimateStoreError("Saved estimates have an unexpected shape.")
        data = raw["estimates"]
        next_number = raw.get("next_number")
        if next_number is not None and (isinstance(next_number, bool) or not isinstance(next_number, int)
                                        or next_number < 1):
            raise EstimateStoreError("Saved estimates have a damaged number counter.")
    else:
        data = raw
    if not isinstance(data, list):
        raise EstimateStoreError("Saved estimates have an unexpected shape.")
    out = []
    seen_ids, seen_numbers = set(), set()
    for item in data:
        if not isinstance(item, dict) or set(item) != set(FIELDS):
            raise EstimateStoreError("A saved estimate has missing or unknown fields.")
        if not isinstance(item["lines"], list) or not all(
                isinstance(line, dict) and set(line) == {"description", "amount"} for line in item["lines"]):
            raise EstimateStoreError("A saved estimate has damaged lines.")
        for key in ("estimate_id", "number", "customer_id", "date", "expiry_date", "terms", "total", "note",
                    "status", "invoice_id"):
            if not isinstance(item[key], str):
                raise EstimateStoreError("A saved estimate has a damaged field.")
        if not item["estimate_id"] or item["estimate_id"] in seen_ids:
            raise EstimateStoreError("Saved estimates contain a missing or duplicate id.")
        if not item["number"] or item["number"] in seen_numbers:
            raise EstimateStoreError("Saved estimates contain a missing or duplicate number.")
        tail = item["number"][len(PREFIX) + 1:]
        if not item["number"].startswith(PREFIX + "-") or not tail.isdigit():
            raise EstimateStoreError("A saved estimate has a damaged number.")
        seen_ids.add(item["estimate_id"])
        seen_numbers.add(item["number"])
        try:
            record = make_estimate(store, {key: item[key] for key in FIELDS
                                           if key not in ("estimate_id", "number")},
                                   item["estimate_id"], item["number"])
        except EstimateStoreError as error:
            raise EstimateStoreError(f"Saved estimate damaged: {error}") from None
        if record["lines"] != item["lines"]:
            raise EstimateStoreError("Saved estimate damaged: line amounts are not normalized.")
        out.append(record)
    highest = _highest_number(out)
    if next_number is None:
        next_number = highest + 1
    elif next_number <= highest:
        raise EstimateStoreError("Saved estimates have a damaged number counter.")
    return out, next_number


def _load(store):
    return _read(store)[0]


def _save(store, records, next_number):
    update_group(store, GROUP, lambda: {"estimates": []},
                 lambda _old: ({"estimates": records, "next_number": next_number}, None))


def list_estimates(store):
    """Saved estimates in saved order."""
    return _load(store)


def get_estimate(store, estimate_id):
    for record in _load(store):
        if record["estimate_id"] == estimate_id:
            return record
    raise EstimateStoreError(f"No saved estimate with id {estimate_id!r}.")


def create_estimate(store, fields):
    """Save one new open estimate and return it. Numbers are sequential and never reused."""
    records, next_number = _read(store)
    record = make_estimate(store, fields, None, None)
    record["number"] = _number(next_number)
    _save(store, records + [record], next_number + 1)
    return record


def update_estimate(store, estimate_id, fields):
    """Replace one estimate's inputs. A converted estimate cannot be edited. Returns the record."""
    records = _load(store)
    current = next((item for item in records if item["estimate_id"] == estimate_id), None)
    if current is None:
        raise EstimateStoreError(f"No saved estimate with id {estimate_id!r}. Nothing was changed.")
    if current["status"] == "converted":
        raise EstimateStoreError("A converted estimate cannot be edited. Nothing was changed.")
    merged = dict(fields) if isinstance(fields, dict) else {}
    merged["status"] = current["status"]
    merged["invoice_id"] = current["invoice_id"]
    record = make_estimate(store, merged, estimate_id, current["number"])
    counter = _read(store)[1]
    _save(store, [record if item["estimate_id"] == estimate_id else item for item in records], counter)
    return record


def set_status(store, estimate_id, status):
    """Set open, refused or expired on a saved estimate. Converted status is set only by conversion."""
    if status not in USER_STATUSES:
        raise EstimateStoreError("Status can be set to open, refused or expired only.")
    records = _load(store)
    current = next((item for item in records if item["estimate_id"] == estimate_id), None)
    if current is None:
        raise EstimateStoreError(f"No saved estimate with id {estimate_id!r}. Nothing was changed.")
    if current["status"] == "converted":
        raise EstimateStoreError("A converted estimate cannot change status. Nothing was changed.")
    counter = _read(store)[1]
    current["status"] = status
    _save(store, records, counter)
    return current


def remove_estimate(store, estimate_id):
    """Remove one estimate that is not converted."""
    records = _load(store)
    current = next((item for item in records if item["estimate_id"] == estimate_id), None)
    if current is None:
        raise EstimateStoreError(f"No saved estimate with id {estimate_id!r}. Nothing was removed.")
    if current["status"] == "converted":
        raise EstimateStoreError("A converted estimate cannot be removed. Nothing was removed.")
    counter = _read(store)[1]
    kept = [item for item in records if item["estimate_id"] != estimate_id]
    _save(store, kept, counter)
    return kept


def convert_to_invoice(store, estimate_id):
    """Create one saved invoice from an open estimate through party_book. Returns the invoice id.
    Never posts to the ledger."""
    records = _load(store)
    current = next((item for item in records if item["estimate_id"] == estimate_id), None)
    if current is None:
        raise EstimateStoreError(f"No saved estimate with id {estimate_id!r}. Nothing was converted.")
    if current["status"] == "converted":
        raise EstimateStoreError(f"Estimate {current['number']} is already converted to {current['invoice_id']}.")
    if current["status"] != "open":
        raise EstimateStoreError(f"Only an open estimate can be converted; {current['number']} is {current['status']}.")
    if Decimal(current["total"]) <= 0:
        raise EstimateStoreError("An estimate with a zero total cannot be converted to an invoice.")
    try:
        invoice_id = party_book.create_document(
            store, "AR", current["customer_id"], Decimal(current["total"]), current["date"],
            terms=current["terms"] or None,
            lines=[(line["description"], Decimal(line["amount"])) for line in current["lines"]])
    except party_book.RecordError as error:
        raise EstimateStoreError(str(error)) from None
    counter = _read(store)[1]
    current["status"] = "converted"
    current["invoice_id"] = invoice_id
    _save(store, records, counter)
    return invoice_id
