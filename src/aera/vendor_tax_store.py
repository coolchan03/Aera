"""Vendor W-9 and 1099 tracking saved in records group "vendor_tax".

Records only: no tax form is produced, no threshold is built in, nothing posts to the ledger.
A threshold must be typed by the user together with a source text. The W-9 state rules come from
aera.vendors; only a masked last four digits of a tax id may be stored, never a full tax id.
Paid totals per vendor and calendar year are summed from saved vendor payments in the records
group "receivables" (bills of kind AP, payment date inside the year) and from paid-now purchase
expenses in the records group "purchases" that name a saved vendor, have a date inside the year
and are not voided. Vendor refunds are not deducted because saved refunds carry no date.
"""
from decimal import Decimal, InvalidOperation

from aera.company_records import load_state, update_group
from aera.vendors import Vendor, VendorError, W9Record, vendors_needing_w9, w9_mark_missing, \
    w9_receive, w9_request

GROUP = "vendor_tax"
STATUSES = ("missing", "requested", "received")
FIELDS = ("party_id", "eligible_1099", "eligibility_reason", "w9_status", "requested_on",
          "received_on", "document_sha256", "last_four")
NOT_TRACKED = "not tracked"


class VendorTaxError(ValueError):
    """Refused with a reason. Nothing was written when this is raised."""


def _text(value, label, limit=200):
    if value is None:
        return ""
    if not isinstance(value, str):
        raise VendorTaxError(f"{label} must be text. Nothing was saved.")
    text = value.strip()
    if len(text) > limit:
        raise VendorTaxError(f"{label} must be at most {limit} characters. Nothing was saved.")
    return text


def _iso(value, label, *, allow_blank=False):
    text = _text(value, label, 10)
    if not text and allow_blank:
        return ""
    from datetime import date
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise VendorTaxError(f"{label} must be an ISO date (YYYY-MM-DD). Nothing was saved.") from None


def _vendors(store):
    """Saved vendor parties as an ordered list of dicts."""
    state = load_state(store)
    parties = state.get("parties", [])
    if not isinstance(parties, list):
        raise VendorTaxError("saved parties are not a list. Nothing was saved.")
    return [p for p in parties if isinstance(p, dict) and p.get("kind") == "vendor"]


def _require_vendor(store, party_id):
    for party in _vendors(store):
        if party.get("id") == party_id:
            return party
    raise VendorTaxError("choose a vendor that is saved in this company. Nothing was saved.")


def _clean_entry(raw, vendor_ids):
    if not isinstance(raw, dict) or set(raw) != set(FIELDS):
        raise VendorTaxError("a saved vendor tax entry has missing or unknown fields.")
    party_id = raw["party_id"]
    if not isinstance(party_id, str) or party_id not in vendor_ids:
        raise VendorTaxError("a saved vendor tax entry names a vendor that is not saved in this company.")
    eligible = raw["eligible_1099"]
    if not isinstance(eligible, bool):
        raise VendorTaxError("a saved vendor tax entry has a non-true/false 1099 flag.")
    reason = _text(raw["eligibility_reason"], "Eligibility reason")
    if eligible and not reason:
        raise VendorTaxError("a saved vendor tax entry is 1099 eligible without a reason.")
    status = raw["w9_status"]
    if status not in STATUSES:
        raise VendorTaxError("a saved vendor tax entry has an unknown W-9 status.")
    requested_on = _iso(raw["requested_on"], "Requested date", allow_blank=True)
    received_on = _iso(raw["received_on"], "Received date", allow_blank=True)
    digest = raw["document_sha256"]
    if not isinstance(digest, str) or (digest and len(digest) != 64):
        raise VendorTaxError("a saved vendor tax entry has an invalid document digest.")
    last_four = raw["last_four"]
    if not isinstance(last_four, str):
        raise VendorTaxError("a saved vendor tax entry has invalid last four digits.")
    if status == "missing":
        if received_on or digest or last_four:
            raise VendorTaxError("a missing W-9 entry cannot carry received details.")
    elif status == "requested":
        if not requested_on or received_on or digest or last_four:
            raise VendorTaxError("a requested W-9 entry needs a request date only.")
    else:
        try:
            if not requested_on:
                raise VendorTaxError("a received W-9 entry needs a request date.")
            # Reuse the vendors W-9 rules to check digest and last four digits.
            base = W9Record(party_id, "requested", requested_on)
            w9_receive(base, received_on, digest, last_four or None)
        except VendorError as error:
            raise VendorTaxError(f"a saved vendor tax entry is invalid: {error}") from None
    if last_four and (len(last_four) != 4 or not last_four.isdigit()):
        raise VendorTaxError("a saved vendor tax entry has invalid last four digits.")
    return {"party_id": party_id, "eligible_1099": eligible, "eligibility_reason": reason,
            "w9_status": status, "requested_on": requested_on, "received_on": received_on,
            "document_sha256": digest, "last_four": last_four}


def _decode(raw, vendor_ids):
    if not isinstance(raw, dict) or set(raw) != {"vendors"} or not isinstance(raw["vendors"], list):
        raise VendorTaxError("saved vendor tax tracking is not in the expected shape.")
    entries = []
    seen = set()
    for item in raw["vendors"]:
        entry = _clean_entry(item, vendor_ids)
        if entry["party_id"] in seen:
            raise VendorTaxError("saved vendor tax tracking contains a duplicate vendor.")
        seen.add(entry["party_id"])
        entries.append(entry)
    return entries


def _load(store):
    state = load_state(store)
    if GROUP not in state:
        return []
    return _decode(state[GROUP], {p["id"] for p in _vendors(store)})


def _write(store, entries):
    entries = sorted(entries, key=lambda e: e["party_id"])
    update_group(store, GROUP, dict, lambda _old: ({"vendors": entries}, None))


def _entry_fields(entry):
    return {key: entry[key] for key in FIELDS}


def list_entries(store):
    """All saved vendor tax entries in vendor order."""
    entries = _load(store)
    order = {p["id"]: index for index, p in enumerate(_vendors(store))}
    return sorted(entries, key=lambda e: order.get(e["party_id"], 0))


def get_entry(store, party_id):
    """The saved entry for one vendor, or None when the vendor is not tracked."""
    _require_vendor(store, party_id)
    return next((e for e in _load(store) if e["party_id"] == party_id), None)


def _new_entry(party_id):
    return {"party_id": party_id, "eligible_1099": False, "eligibility_reason": "",
            "w9_status": "missing", "requested_on": "", "received_on": "",
            "document_sha256": "", "last_four": ""}


def _change(store, party_id, mutate):
    _require_vendor(store, party_id)
    entries = _load(store)
    existing = next((e for e in entries if e["party_id"] == party_id), None)
    base = dict(existing) if existing is not None else _new_entry(party_id)
    changed = mutate(base)
    changed["party_id"] = party_id
    clean = _clean_entry(changed, {party_id})
    others = [e for e in entries if e["party_id"] != party_id]
    _write(store, others + [clean])
    return clean


def set_eligibility(store, party_id, eligible, reason):
    """Set the 1099 eligibility flag and its required reason for a saved vendor."""
    if not isinstance(eligible, bool):
        raise VendorTaxError("1099 eligibility must be true or false. Nothing was saved.")
    clean_reason = _text(reason, "Eligibility reason")
    vendor = _require_vendor(store, party_id)
    try:
        Vendor(party_id, vendor.get("name", "Vendor"), w9_on_file=False, eligible_1099=eligible,
               eligibility_reason=clean_reason)
    except VendorError as error:
        raise VendorTaxError(f"{error}. Nothing was saved.") from None

    def mutate(entry):
        entry["eligible_1099"] = eligible
        entry["eligibility_reason"] = clean_reason
        return entry

    return _change(store, party_id, mutate)


def _record(entry):
    return W9Record(entry["party_id"], entry["w9_status"], entry["requested_on"],
                    entry["received_on"], entry["document_sha256"], entry["last_four"])


def request_w9(store, party_id, requested_on):
    """Mark a W-9 as requested (only allowed while the status is missing or not tracked)."""
    _require_vendor(store, party_id)
    date_text = _iso(requested_on, "Request date")

    def mutate(entry):
        previous = _record(entry) if (entry["w9_status"] != "missing" or entry["requested_on"]) else None
        try:
            record = w9_request(party_id, date_text, previous=previous)
        except VendorError as error:
            raise VendorTaxError(f"{error}. Nothing was saved.") from None
        entry.update({"w9_status": record.status, "requested_on": record.requested_on,
                      "received_on": "", "document_sha256": "", "last_four": ""})
        return entry

    return _change(store, party_id, mutate)


def receive_w9(store, party_id, received_on, document_sha256, last_four=None):
    """Mark a requested W-9 as received with its document digest and optional masked last four digits."""
    _require_vendor(store, party_id)
    if last_four in ("", None):
        last_four = None
    _iso(received_on, "Received date")

    def mutate(entry):
        if not entry["requested_on"]:
            raise VendorTaxError("a W-9 can only be received after it is requested. Nothing was saved.")
        try:
            record = w9_receive(_record(entry), received_on.strip(), document_sha256, last_four)
        except VendorError as error:
            raise VendorTaxError(f"{error}. Nothing was saved.") from None
        entry.update({"w9_status": record.status, "received_on": record.received_on,
                      "document_sha256": record.document_sha256, "last_four": record.last_four})
        return entry

    return _change(store, party_id, mutate)


def mark_w9_missing(store, party_id, on):
    """Mark a requested W-9 as missing again (for example after no reply)."""
    _require_vendor(store, party_id)
    _iso(on, "Date")

    def mutate(entry):
        if not entry["requested_on"]:
            raise VendorTaxError("only a requested W-9 can be marked missing. Nothing was saved.")
        try:
            record = w9_mark_missing(_record(entry), on.strip())
        except VendorError as error:
            raise VendorTaxError(f"{error}. Nothing was saved.") from None
        entry.update({"w9_status": record.status, "requested_on": record.requested_on,
                      "received_on": "", "document_sha256": "", "last_four": ""})
        return entry

    return _change(store, party_id, mutate)


def remove_entry(store, party_id):
    """Remove the tracking entry for a saved vendor. The vendor record stays."""
    _require_vendor(store, party_id)
    entries = _load(store)
    kept = [e for e in entries if e["party_id"] != party_id]
    if len(kept) == len(entries):
        raise VendorTaxError("that vendor is not tracked, so nothing was removed.")
    _write(store, kept)
    return True


def _year(value):
    if isinstance(value, bool):
        raise VendorTaxError("year must be a whole number from 1900 to 2100.")
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise VendorTaxError("year must be a whole number from 1900 to 2100.") from None
    if str(value).strip() != str(number):
        raise VendorTaxError("year must be a whole number from 1900 to 2100.")
    if not 1900 <= number <= 2100:
        raise VendorTaxError("year must be a whole number from 1900 to 2100.")
    return number


def paid_by_vendor(store, year):
    """Total saved vendor payments and paid-now expenses per vendor for one calendar year.
    Bill payments come from saved vendor payments (by payment date). Paid-now expenses come from
the records group "purchases": expenses whose status is not voided, that name a saved vendor and
whose date is inside the year. Dated refunds of saved vendor bill payments inside the year are
deducted from the same vendor's total. A refund saved before dates were stored is skipped, not
guessed.
"""
    year = _year(year)
    prefix = f"{year:04d}-"
    vendor_ids = {p["id"] for p in _vendors(store)}
    state = load_state(store)
    totals = {}
    book = state.get("receivables")
    if book is not None:
        data = book.to_dict() if hasattr(book, "to_dict") else book
        for document in data.get("documents", []):
            if document.get("kind") != "AP" or document.get("party") not in vendor_ids:
                continue
            for payment in document.get("payments", []):
                if len(payment) < 3 or not str(payment[2] or "").startswith(prefix):
                    continue
                try:
                    amount = Decimal(str(payment[1]))
                except (InvalidOperation, ValueError):
                    raise VendorTaxError("a saved payment amount is not a number.") from None
                if not amount.is_finite() or amount <= 0:
                    raise VendorTaxError("a saved payment amount is not positive.")
                totals[document["party"]] = totals.get(document["party"], Decimal("0.00")) + amount
            for refund in document.get("refunds", []):
                # Saved refund rows are [refund_id, payment_id, amount] or [..., date].
                if not isinstance(refund, (list, tuple)) or len(refund) < 4:
                    continue
                refund_date = refund[3]
                if not isinstance(refund_date, str) or not refund_date.startswith(prefix):
                    continue
                try:
                    amount = Decimal(str(refund[2]))
                except (InvalidOperation, ValueError):
                    raise VendorTaxError("a saved refund amount is not a number.") from None
                if not amount.is_finite() or amount <= 0:
                    raise VendorTaxError("a saved refund amount is not positive.")
                totals[document["party"]] = totals.get(document["party"], Decimal("0.00")) - amount
    purchases = state.get("purchases")
    if purchases is not None:
        if not isinstance(purchases, dict) or not isinstance(purchases.get("expenses"), list):
            raise VendorTaxError("saved purchases records are damaged.")
        for expense in purchases["expenses"]:
            if not isinstance(expense, dict):
                raise VendorTaxError("saved purchases records are damaged.")
            status = expense.get("status")
            if status not in ("posted", "voided"):
                raise VendorTaxError("a saved expense has an unknown status.")
            if status == "voided":
                continue
            vendor_id = expense.get("vendor_id", "")
            if not isinstance(vendor_id, str):
                raise VendorTaxError("saved purchases records are damaged.")
            if not vendor_id or vendor_id not in vendor_ids:
                continue
            expense_date = expense.get("date")
            if not isinstance(expense_date, str):
                raise VendorTaxError("saved purchases records are damaged.")
            if not expense_date.startswith(prefix):
                continue
            try:
                amount = Decimal(str(expense.get("total")))
            except (InvalidOperation, ValueError):
                raise VendorTaxError("a saved expense total is not a number.") from None
            if not amount.is_finite() or amount <= 0:
                raise VendorTaxError("a saved expense total is not positive.")
            totals[vendor_id] = totals.get(vendor_id, Decimal("0.00")) + amount
    return {party_id: max(totals[party_id], Decimal("0.00")) for party_id in sorted(totals)}


def total_paid(store, year):
    """All saved vendor payments and paid-now expenses in the year added together."""
    return sum(paid_by_vendor(store, year).values(), Decimal("0.00"))


def _threshold(value):
    if isinstance(value, bool) or value is None:
        raise VendorTaxError("type the threshold amount. No threshold is built in.")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise VendorTaxError("threshold must be a number. Nothing was saved.") from None
    if not number.is_finite() or number < 0:
        raise VendorTaxError("threshold must be zero or positive. Nothing was saved.")
    return number


def w9_summary(store, year, threshold, threshold_source):
    """Vendor rows with paid totals and which vendors need a W-9 at the user-typed threshold."""
    year = _year(year)
    source = _text(threshold_source, "Threshold source")
    if not source:
        raise VendorTaxError("type the source for the threshold (rule year or authority). No threshold is built in.")
    threshold_value = _threshold(threshold)
    entries = {e["party_id"]: e for e in _load(store)}
    paid = paid_by_vendor(store, year)
    vendors = _vendors(store)
    candidates = []
    for party in vendors:
        entry = entries.get(party["id"])
        eligible = bool(entry and entry["eligible_1099"])
        reason = entry["eligibility_reason"] if entry else ""
        w9_on_file = bool(entry and entry["w9_status"] == "received")
        try:
            candidates.append(Vendor(party["id"], party.get("name", ""), w9_on_file=w9_on_file,
                                     eligible_1099=eligible, eligibility_reason=reason))
        except VendorError as error:
            raise VendorTaxError(f"{error}.") from None
    try:
        flagged = vendors_needing_w9(candidates, paid, threshold_value, source)
    except VendorError as error:
        raise VendorTaxError(str(error)) from None
    flagged_ids = {v.vendor_id for v in flagged}
    rows = []
    for party in sorted(vendors, key=lambda p: (str(p.get("name", "")).lower(), p["id"])):
        entry = entries.get(party["id"])
        rows.append({"party_id": party["id"], "name": party.get("name", ""),
                     "eligible_1099": bool(entry and entry["eligible_1099"]),
                     "eligibility_reason": entry["eligibility_reason"] if entry else "",
                     "w9_status": entry["w9_status"] if entry else NOT_TRACKED,
                     "paid_total": paid.get(party["id"], Decimal("0.00")),
                     "needs_w9": party["id"] in flagged_ids})
    return {"year": year, "threshold": threshold_value, "threshold_source": source, "rows": rows,
            "total_paid": sum((r["paid_total"] for r in rows), Decimal("0.00"))}
