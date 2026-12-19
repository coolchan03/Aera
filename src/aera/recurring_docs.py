"""Recurring invoice templates saved in records group "recurring_docs". Records only; nothing posts.

A template holds a customer, one or more lines, optional terms, a frequency, the next invoice date
and a paused flag. "Create invoice now" makes one saved invoice through aera.party_book and moves
the next date forward by the frequency. The next date never moves backward. Numbers are RINV-0001,
RINV-0002, ... and are never reused because the counter is saved. Every refusal raises
RecurringDocError and writes nothing.
"""
from datetime import date
from decimal import Decimal, InvalidOperation
from uuid import uuid4

from aera import party_book
from aera.company_records import load_state, update_group
from aera.recurring import FREQUENCIES, RecurringError, advance_date

GROUP = "recurring_docs"
PREFIX = "RINV"
FIELDS = ("template_id", "number", "name", "customer_id", "lines", "total", "terms", "frequency",
          "next_date", "paused", "last_created_on", "last_invoice_id")
CENT = Decimal("0.01")
MAX_LINES = 50


class RecurringDocError(ValueError):
    """Refused with a reason. Nothing was written when this is raised."""


def _text(value, label, limit=200, *, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise RecurringDocError(f"{label} must be text.")
    text = value.strip()
    if required and not text:
        raise RecurringDocError(f"{label} is required.")
    if len(text) > limit:
        raise RecurringDocError(f"{label} must be at most {limit} characters.")
    return text


def _iso(value, label, *, required=True):
    text = "" if value is None else value
    if not isinstance(text, str):
        raise RecurringDocError(f"{label} must be an ISO date (YYYY-MM-DD).")
    text = text.strip()
    if not text:
        if required:
            raise RecurringDocError(f"{label} is required.")
        return ""
    try:
        return date.fromisoformat(text).isoformat() if len(text) == 10 else _bad(label)
    except ValueError:
        return _bad(label)


def _bad(label):
    raise RecurringDocError(f"{label} must be a real date (YYYY-MM-DD).")


def _amount(value, label):
    if isinstance(value, bool):
        raise RecurringDocError(f"{label} must be a number from zero with at most two decimal places.")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise RecurringDocError(f"{label} must be a number from zero with at most two decimal places.") from None
    if not number.is_finite() or number < 0:
        raise RecurringDocError(f"{label} must be a number from zero with at most two decimal places.")
    if number.as_tuple().exponent < -2:
        raise RecurringDocError(f"{label} must be a number from zero with at most two decimal places.")
    return number.quantize(CENT)


def _lines(raw):
    if not isinstance(raw, (list, tuple)) or not raw:
        raise RecurringDocError("Add at least one line to the template.")
    if len(raw) > MAX_LINES:
        raise RecurringDocError(f"A template can have at most {MAX_LINES} lines.")
    lines = []
    total = Decimal("0.00")
    for entry in raw:
        if not isinstance(entry, (list, tuple, dict)):
            raise RecurringDocError("Each line needs a description and an amount.")
        if isinstance(entry, dict):
            if set(entry) != {"description", "amount"}:
                raise RecurringDocError("Each line needs a description and an amount.")
            description, amount = entry["description"], entry["amount"]
        else:
            if len(entry) != 2:
                raise RecurringDocError("Each line needs a description and an amount.")
            description, amount = entry
        clean = _text(description, "Line description", 200, required=True)
        money = _amount(amount, f"Amount for {clean!r}")
        lines.append({"description": clean, "amount": format(money, "f")})
        total += money
    if total.quantize(CENT) <= 0:
        raise RecurringDocError("A template needs a total above zero.")
    return lines, total.quantize(CENT)


def _number_text(next_number):
    return f"{PREFIX}-{next_number:04d}"


def _highest_number(records):
    highest = 0
    for record in records:
        number = record["number"]
        if number.startswith(PREFIX + "-") and number[len(PREFIX) + 1:].isdigit():
            highest = max(highest, int(number[len(PREFIX) + 1:]))
    return highest


def _customer_id(store, value):
    customer_id = _text(value, "Customer", 128, required=True)
    try:
        parties = party_book.list_parties(store)
    except party_book.RecordError as error:
        raise RecurringDocError(str(error)) from None
    if not any(party["id"] == customer_id and party["kind"] == "customer" for party in parties):
        raise RecurringDocError("Choose a customer that exists in this company.")
    return customer_id


def make_template(store, fields, template_id=None, number=None):
    """Validate inputs and return one normalized template record (not saved)."""
    if not isinstance(fields, dict):
        raise RecurringDocError("Template fields must be an object.")
    frequency = fields.get("frequency")
    if frequency not in FREQUENCIES:
        raise RecurringDocError(f"Frequency must be one of: {', '.join(FREQUENCIES)}.")
    paused = fields.get("paused", False)
    if not isinstance(paused, bool):
        raise RecurringDocError("Paused must be true or false.")
    lines, total = _lines(fields.get("lines"))
    if fields.get("total") not in (None, ""):
        supplied = _amount(fields.get("total"), "Total")
        if supplied != total:
            raise RecurringDocError(f"Total {supplied} does not match the line sum {total}.")
    clean_number = number
    if clean_number is not None:
        clean_number = _text(clean_number, "Template number", 40, required=True)
        tail = clean_number[len(PREFIX) + 1:]
        if not clean_number.startswith(PREFIX + "-") or not tail.isdigit():
            raise RecurringDocError(f"Template number must look like {PREFIX}-0001.")
    return {
        "template_id": template_id or str(uuid4().hex),
        "number": clean_number,
        "name": _text(fields.get("name"), "Name", 200, required=True),
        "customer_id": _customer_id(store, fields.get("customer_id")),
        "lines": lines,
        "total": format(total, "f"),
        "terms": _text(fields.get("terms"), "Terms", 100),
        "frequency": frequency,
        "next_date": _iso(fields.get("next_date"), "Next date"),
        "paused": paused,
        "last_created_on": _iso(fields.get("last_created_on"), "Last created date", required=False),
        "last_invoice_id": _text(fields.get("last_invoice_id"), "Last invoice id", 128),
    }


def _read(store):
    """(saved templates, next number counter). A shape without next_number derives the counter."""
    raw = load_state(store).get(GROUP)
    if raw is None:
        return [], 1
    next_number = None
    if isinstance(raw, dict):
        if set(raw) - {"templates", "next_number"} or "templates" not in raw:
            raise RecurringDocError("Saved recurring invoices have an unexpected shape.")
        data = raw["templates"]
        next_number = raw.get("next_number")
        if next_number is not None and (isinstance(next_number, bool) or not isinstance(next_number, int)
                                        or next_number < 1):
            raise RecurringDocError("Saved recurring invoices have a damaged number counter.")
    elif isinstance(raw, list):
        data = raw
    else:
        raise RecurringDocError("Saved recurring invoices have an unexpected shape.")
    if not isinstance(data, list):
        raise RecurringDocError("Saved recurring invoices have an unexpected shape.")
    out = []
    seen_ids, seen_numbers = set(), set()
    for item in data:
        if not isinstance(item, dict) or set(item) != set(FIELDS):
            raise RecurringDocError("A saved recurring invoice has missing or unknown fields.")
        if not isinstance(item["lines"], list) or not all(
                isinstance(line, dict) and set(line) == {"description", "amount"} for line in item["lines"]):
            raise RecurringDocError("A saved recurring invoice has damaged lines.")
        if not isinstance(item["paused"], bool):
            raise RecurringDocError("A saved recurring invoice has a damaged paused flag.")
        for key in ("template_id", "number", "name", "customer_id", "total", "terms", "frequency",
                    "next_date", "last_created_on", "last_invoice_id"):
            if not isinstance(item[key], str):
                raise RecurringDocError("A saved recurring invoice has a damaged field.")
        if not item["template_id"] or item["template_id"] in seen_ids:
            raise RecurringDocError("Saved recurring invoices contain a missing or duplicate id.")
        tail = item["number"][len(PREFIX) + 1:]
        if not item["number"].startswith(PREFIX + "-") or not tail.isdigit():
            raise RecurringDocError("A saved recurring invoice has a damaged number.")
        if item["number"] in seen_numbers:
            raise RecurringDocError("Saved recurring invoices contain a duplicate number.")
        seen_ids.add(item["template_id"])
        seen_numbers.add(item["number"])
        try:
            record = make_template(store, {key: item[key] for key in FIELDS
                                           if key not in ("template_id", "number")},
                                   item["template_id"], item["number"])
        except RecurringDocError as error:
            raise RecurringDocError(f"Saved recurring invoice damaged: {error}") from None
        if record["lines"] != item["lines"]:
            raise RecurringDocError("Saved recurring invoice damaged: line amounts are not normalized.")
        out.append(record)
    highest = _highest_number(out)
    if next_number is None:
        next_number = highest + 1
    elif next_number <= highest:
        raise RecurringDocError("Saved recurring invoices have a damaged number counter.")
    return out, next_number


def _save(store, templates, next_number):
    update_group(store, GROUP, lambda: {"templates": []},
                 lambda _old: ({"templates": templates, "next_number": next_number}, None))


def list_templates(store):
    """Saved recurring invoice templates in saved order."""
    return _read(store)[0]


def get_template(store, template_id):
    for record in list_templates(store):
        if record["template_id"] == template_id:
            return record
    raise RecurringDocError(f"No saved recurring invoice with id {template_id!r}.")


def create_template(store, fields):
    """Save one new template and return it. Numbers are sequential and never reused."""
    templates, next_number = _read(store)
    record = make_template(store, fields)
    record["number"] = _number_text(next_number)
    _save(store, templates + [record], next_number + 1)
    return record


def update_template(store, template_id, fields):
    """Replace one template's inputs, keeping its number, last created date and last invoice.
    A missing paused value keeps the saved one. Returns the updated record."""
    templates, next_number = _read(store)
    current = next((item for item in templates if item["template_id"] == template_id), None)
    if current is None:
        raise RecurringDocError(f"No saved recurring invoice with id {template_id!r}. Nothing was changed.")
    merged = dict(fields) if isinstance(fields, dict) else {}
    merged.setdefault("paused", current["paused"])
    merged["last_created_on"] = current["last_created_on"]
    merged["last_invoice_id"] = current["last_invoice_id"]
    record = make_template(store, merged, template_id, current["number"])
    _save(store, [record if item["template_id"] == template_id else item for item in templates], next_number)
    return record


def delete_template(store, template_id):
    """Remove one template. Returns the remaining templates."""
    templates, next_number = _read(store)
    if not any(item["template_id"] == template_id for item in templates):
        raise RecurringDocError(f"No saved recurring invoice with id {template_id!r}. Nothing was removed.")
    kept = [item for item in templates if item["template_id"] != template_id]
    _save(store, kept, next_number)
    return kept


def set_paused(store, template_id, paused):
    """Pause or resume a template. Returns the updated record."""
    if not isinstance(paused, bool):
        raise RecurringDocError("Paused must be true or false.")
    templates, next_number = _read(store)
    current = next((item for item in templates if item["template_id"] == template_id), None)
    if current is None:
        raise RecurringDocError(f"No saved recurring invoice with id {template_id!r}. Nothing was changed.")
    current["paused"] = paused
    _save(store, templates, next_number)
    return current


def due_templates(store, as_of):
    """Templates not paused whose next date is on or before as_of, earliest first."""
    anchor = _iso(as_of, "As-of date")
    due = [item for item in list_templates(store) if not item["paused"] and item["next_date"] <= anchor]
    return sorted(due, key=lambda item: (item["next_date"], item["number"]))


def create_now(store, template_id, on_date=None):
    """Create one saved invoice from a template and move its next date forward. Returns the invoice id.

    The invoice date is on_date when given, else the template's next date. The next date is the later
    of the saved next date and the chosen date advanced by the frequency, so it never moves backward.
    The invoice is a saved record only; nothing posts to the ledger. Works even when paused.
    """
    templates, next_number = _read(store)
    template = next((item for item in templates if item["template_id"] == template_id), None)
    if template is None:
        raise RecurringDocError(f"No saved recurring invoice with id {template_id!r}. Nothing was created.")
    chosen = template["next_date"] if on_date in (None, "") else _iso(on_date, "Invoice date")
    try:
        invoice_id = party_book.create_document(
            store, "AR", template["customer_id"], Decimal(template["total"]), chosen,
            terms=template["terms"] or None,
            lines=[(line["description"], Decimal(line["amount"])) for line in template["lines"]])
    except party_book.RecordError as error:
        raise RecurringDocError(str(error)) from None
    try:
        candidate = advance_date(chosen, template["frequency"])
    except RecurringError as error:
        raise RecurringDocError(str(error)) from None
    template["next_date"] = max(template["next_date"], candidate)
    template["last_created_on"] = chosen
    template["last_invoice_id"] = invoice_id
    _save(store, templates, next_number)
    return invoice_id
