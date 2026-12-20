"""Saved payroll and sales-tax filing history (records only, not an official filing).

Records live in the raw company records group ``tax_filings``. They record what the user says
was filed or paid, with dates and evidence. Aera does not e-file, does not submit payments and
does not invent a filing requirement, rate or due date.
"""
import csv
import io
from datetime import date
from decimal import Decimal, InvalidOperation

from aera.company_records import load_state, update_group

GROUP = "tax_filings"
CENT = Decimal("0.01")
KINDS = ("payroll_withholding", "payroll_unemployment", "sales_tax", "use_tax",
         "local_sales_tax", "other")
STATUSES = ("planned", "filed", "paid")
DISCLAIMER = ("Records only. Aera does not file a return or send a payment. Confirm every "
              "amount, period and confirmation number with the tax agency.")
COLUMNS = ("filing_id", "kind", "jurisdiction", "period_start", "period_end", "due_on",
           "filed_on", "status", "amount_due", "amount_paid", "confirmation", "source", "notes")


class FilingHistoryError(ValueError):
    """Refused with a reason. Nothing was saved or changed."""


def _text(value, label, limit=300, *, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise FilingHistoryError(f"{label} must be text")
    clean = value.strip()
    if required and not clean:
        raise FilingHistoryError(f"{label} is required")
    if len(clean) > limit:
        raise FilingHistoryError(f"{label} must be at most {limit} characters")
    return clean


def _date(value, label, *, required=False):
    if value in (None, ""):
        if required:
            raise FilingHistoryError(f"{label} is required")
        return ""
    try:
        return date.fromisoformat(str(value).strip()).isoformat()
    except ValueError:
        raise FilingHistoryError(f"{label} must be YYYY-MM-DD") from None


def _money(value, label):
    if isinstance(value, bool) or value is None or str(value).strip() == "":
        raise FilingHistoryError(f"{label} must be a money amount")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise FilingHistoryError(f"{label} must be a money amount") from None
    if not number.is_finite() or number < 0:
        raise FilingHistoryError(f"{label} must be zero or greater")
    if number != number.quantize(CENT):
        raise FilingHistoryError(f"{label} can have at most two decimal places")
    return format(number.quantize(CENT), "f")


def validate_filing(fields):
    if not isinstance(fields, dict):
        raise FilingHistoryError("a filing record must be fields")
    required = {"filing_id", "kind", "jurisdiction", "period_start", "period_end",
                "amount_due", "status"}
    missing = sorted(required - set(fields))
    if missing:
        raise FilingHistoryError(f"missing filing field(s): {', '.join(missing)}")
    filing_id = _text(fields["filing_id"], "filing_id", 80, required=True)
    kind = fields["kind"]
    if kind not in KINDS:
        raise FilingHistoryError("kind must be one of " + ", ".join(KINDS))
    jurisdiction = _text(fields["jurisdiction"], "jurisdiction", 2, required=True).upper()
    if len(jurisdiction) != 2 or not jurisdiction.isalpha():
        raise FilingHistoryError("jurisdiction must be a two-letter code (for example US, IL or TX)")
    start = _date(fields["period_start"], "period_start", required=True)
    end = _date(fields["period_end"], "period_end", required=True)
    if end < start:
        raise FilingHistoryError("period_end cannot be before period_start")
    due_on = _date(fields.get("due_on"), "due_on")
    filed_on = _date(fields.get("filed_on"), "filed_on")
    status = fields["status"]
    if status not in STATUSES:
        raise FilingHistoryError("status must be one of " + ", ".join(STATUSES))
    if status in ("filed", "paid") and not filed_on:
        raise FilingHistoryError("a filed or paid record needs filed_on")
    amount_due = _money(fields["amount_due"], "amount_due")
    amount_paid = _money(fields.get("amount_paid", "0"), "amount_paid")
    if status == "paid" and Decimal(amount_paid) <= 0:
        raise FilingHistoryError("a paid record needs a positive amount_paid")
    confirmation = _text(fields.get("confirmation"), "confirmation", 120)
    source = _text(fields.get("source"), "source", 300)
    notes = _text(fields.get("notes"), "notes", 500)
    if status in ("filed", "paid") and not (confirmation or source):
        raise FilingHistoryError("a filed or paid record needs a confirmation number or a source note")
    return {"filing_id": filing_id, "kind": kind, "jurisdiction": jurisdiction,
            "period_start": start, "period_end": end, "due_on": due_on, "filed_on": filed_on,
            "status": status, "amount_due": amount_due, "amount_paid": amount_paid,
            "confirmation": confirmation, "source": source, "notes": notes}


def _raw(store):
    raw = load_state(store).get(GROUP, ())
    if raw is None:
        return []
    if not isinstance(raw, (list, tuple)):
        raise FilingHistoryError("saved filing history has an unexpected shape")
    return list(raw)


def list_filings(store):
    """All saved filing records, validated and in saved order."""
    clean = []
    for item in _raw(store):
        try:
            clean.append(validate_filing(item))
        except FilingHistoryError as error:
            raise FilingHistoryError(f"saved filing history could not be read: {error}") from None
    return clean


def get_filing(store, filing_id):
    wanted = _text(filing_id, "filing_id", 80, required=True)
    for item in list_filings(store):
        if item["filing_id"] == wanted:
            return item
    raise FilingHistoryError(f"no saved filing record {wanted!r}")


def add_filing(store, fields):
    """Append one validated filing record. A duplicate filing_id is refused; nothing changes."""
    clean = validate_filing(fields)
    if any(item["filing_id"] == clean["filing_id"] for item in list_filings(store)):
        raise FilingHistoryError(f"filing record {clean['filing_id']!r} already exists")

    def mutate(current):
        records = list(current) if isinstance(current, (list, tuple)) else []
        records.append(clean)
        return records, clean

    return update_group(store, GROUP, list, mutate)


def update_filing(store, filing_id, fields):
    """Replace one saved filing record, keeping its position. Refuses a missing id."""
    wanted = _text(filing_id, "filing_id", 80, required=True)
    data = dict(fields) if isinstance(fields, dict) else fields
    if isinstance(data, dict):
        if data.get("filing_id") not in (None, "", wanted):
            raise FilingHistoryError("filing_id in fields does not match the requested record")
        data["filing_id"] = wanted
    clean = validate_filing(data)

    def mutate(current):
        records = list(current) if isinstance(current, (list, tuple)) else []
        for index, item in enumerate(records):
            if isinstance(item, dict) and item.get("filing_id") == wanted:
                records[index] = clean
                return records, clean
        raise FilingHistoryError(f"no saved filing record {wanted!r}")

    return update_group(store, GROUP, list, mutate)


def filing_csv(store):
    """Deterministic CSV of all saved filing records. Records only, not an agency upload."""
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=list(COLUMNS), lineterminator="\n")
    writer.writeheader()
    for record in list_filings(store):
        writer.writerow({key: record[key] for key in COLUMNS})
    return output.getvalue()


def totals_by_jurisdiction(store, kind=None, year=None):
    """Saved amount_due and amount_paid totals per jurisdiction, optionally filtered."""
    result = {}
    for record in list_filings(store):
        if kind is not None and record["kind"] != kind:
            continue
        if year is not None and not record["period_start"].startswith(str(year)):
            continue
        key = (record["jurisdiction"], record["kind"])
        bucket = result.setdefault(key, {"amount_due": Decimal("0.00"),
                                         "amount_paid": Decimal("0.00"), "filing_count": 0})
        bucket["amount_due"] += Decimal(record["amount_due"])
        bucket["amount_paid"] += Decimal(record["amount_paid"])
        bucket["filing_count"] += 1
    return {key: {**value, "amount_due": format(value["amount_due"], "f"),
                  "amount_paid": format(value["amount_paid"], "f")}
            for key, value in result.items()}
