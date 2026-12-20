"""Prepaid expense schedules: records group "prepaid" (list of validated records).

A prepaid record stores inputs, plus the ISO dates of schedule rows already posted. Its
schedule is computed on read with exact decimals: the monthly amount is cost / months
rounded half-up to cents, and the final month takes the exact remainder so the rows always
add up to the cost. Month dates keep the start day and clamp to the last day of shorter
months. Nothing posts to the ledger unless post_amortization is called with a service.
"""
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from uuid import NAMESPACE_URL, uuid4, uuid5

from aera.company_records import load_state, update_group
from aera.models import PostingCommand, SplitInput
from aera.postings import post_and_record, read_postings
from aera.storage import CompanyStore

GROUP = "prepaid"
FIELDS = ("prepaid_id", "description", "payee", "cost", "start_date", "months", "expense_account_id",
          "prepaid_account_id", "note", "posted")
CENT = Decimal("0.01")
ACTOR = "aera-prepaid"


class PrepaidStoreError(ValueError):
    """Refused with a reason. Nothing was written when this is raised."""


def _text(value, label, limit=200, *, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise PrepaidStoreError(f"{label} must be text.")
    text = value.strip()
    if required and not text:
        raise PrepaidStoreError(f"{label} is required.")
    if len(text) > limit:
        raise PrepaidStoreError(f"{label} must be at most {limit} characters.")
    return text


def _account(value, label, *, required=False):
    text = _text(value, label, 128, required=required)
    return text


def _cost(value):
    if isinstance(value, bool):
        raise PrepaidStoreError("Cost must be a positive number with at most two decimal places.")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise PrepaidStoreError("Cost must be a positive number with at most two decimal places.") from None
    if not number.is_finite() or number <= 0:
        raise PrepaidStoreError("Cost must be a positive number with at most two decimal places.")
    if number.as_tuple().exponent < -2:
        raise PrepaidStoreError("Cost must be a positive number with at most two decimal places.")
    return number.quantize(CENT)


def _iso(value, label):
    if not isinstance(value, str):
        raise PrepaidStoreError(f"{label} must be an ISO date (YYYY-MM-DD).")
    try:
        return date.fromisoformat(value.strip()).isoformat()
    except ValueError:
        raise PrepaidStoreError(f"{label} must be an ISO date (YYYY-MM-DD).") from None


def _posted(value):
    """Sorted unique ISO dates of schedule rows already posted."""
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        raise PrepaidStoreError("Posted entries must be a list of ISO dates.")
    return sorted({_iso(item, "Posted date") for item in value})


def _months(value):
    if isinstance(value, bool):
        raise PrepaidStoreError("Months must be a whole number from 1 to 120.")
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise PrepaidStoreError("Months must be a whole number from 1 to 120.") from None
    if str(value).strip() != str(number):
        raise PrepaidStoreError("Months must be a whole number from 1 to 120.")
    if not 1 <= number <= 120:
        raise PrepaidStoreError("Months must be a whole number from 1 to 120.")
    return number


def _add_months(start, offset):
    """Same day-of-month offset months later, clamped to the month's last day."""
    month_index = start.month - 1 + offset
    year = start.year + month_index // 12
    month = month_index % 12 + 1
    if month == 12:
        last = 31
    else:
        last = (date(year, month + 1, 1) - date.resolution).day
    return date(year, month, min(start.day, last))


def make_record(fields, prepaid_id=None):
    """Validate one prepaid record from input fields (a dict) or a full record."""
    if not isinstance(fields, dict):
        raise PrepaidStoreError("A prepaid record must be an object.")
    return {
        "prepaid_id": prepaid_id or str(uuid4().hex),
        "description": _text(fields.get("description"), "Description", required=True),
        "payee": _text(fields.get("payee"), "Payee"),
        "cost": _cost(fields.get("cost")),
        "start_date": _iso(fields.get("start_date"), "Start date"),
        "months": _months(fields.get("months")),
        "expense_account_id": _account(fields.get("expense_account_id"), "Expense account", required=True),
        "prepaid_account_id": _account(fields.get("prepaid_account_id"), "Prepaid account"),
        "note": _text(fields.get("note"), "Note"),
        "posted": _posted(fields.get("posted")),
    }


def schedule(record):
    """Rows of the prepaid schedule: month, date, amount, cumulative, remaining. Exact sum = cost."""
    cost = record["cost"]
    months = record["months"]
    start = date.fromisoformat(record["start_date"])
    monthly = (cost / months).quantize(CENT, ROUND_HALF_UP)
    rows = []
    cumulative = Decimal("0.00")
    posted = set(record.get("posted", ()))
    for index in range(months):
        amount = monthly if index < months - 1 else cost - monthly * (months - 1)
        cumulative += amount
        row_date = _add_months(start, index).isoformat()
        rows.append({"month": index + 1, "date": row_date, "amount": amount, "cumulative": cumulative,
                     "remaining": cost - cumulative, "posted": row_date in posted})
    return tuple(rows)


def as_of_schedule(record, as_of):
    """Amortized to date, remaining and next scheduled date for an ISO date."""
    day = _iso(as_of, "As-of date")
    amortized = Decimal("0.00")
    next_date = ""
    for row in schedule(record):
        if row["date"] <= day:
            amortized += row["amount"]
        elif not next_date:
            next_date = row["date"]
    return {"amortized": amortized, "remaining": record["cost"] - amortized, "next_date": next_date}


def posted_amount(record):
    """Total of schedule rows already posted to the ledger."""
    return sum((row["amount"] for row in schedule(record) if row["posted"]), Decimal("0.00"))


def unposted_amount(record):
    """Total of schedule rows not yet posted to the ledger."""
    return record["cost"] - posted_amount(record)


def _encode(records):
    out = []
    for record in records:
        item = {key: record[key] for key in FIELDS if key not in ("cost", "months")}
        item["cost"] = format(record["cost"], "f")
        item["months"] = record["months"]
        item["posted"] = list(record["posted"])
        out.append(item)
    return out


def _decode(raw):
    if not isinstance(raw, list):
        raise PrepaidStoreError("saved prepaids are not a list")
    records = []
    seen = set()
    full = set(FIELDS)
    legacy = full - {"posted"}
    for item in raw:
        if not isinstance(item, dict) or set(item) not in (full, legacy):
            raise PrepaidStoreError("a saved prepaid has missing or unknown fields")
        data = dict(item)
        data.setdefault("posted", [])  # records saved before posting existed have no posted list
        record = make_record(data, data.get("prepaid_id"))
        numbers = {k: v for k, v in data.items() if k not in ("cost", "months")}
        numbers["cost"] = format(record["cost"], "f")
        numbers["months"] = record["months"]
        numbers["posted"] = list(record["posted"])
        if numbers != data:
            raise PrepaidStoreError("a saved prepaid is not normalized")
        if record["prepaid_id"] in seen:
            raise PrepaidStoreError("saved prepaids contain a duplicate id")
        seen.add(record["prepaid_id"])
        records.append(record)
    return tuple(records)


def _load(store):
    return _decode(load_state(store).get(GROUP, []))


def _store(store, records):
    update_group(store, GROUP, list, lambda _old: (_encode(records), None))


def list_prepaids(store):
    """Saved prepaid records in saved order."""
    return _load(store)


def add_prepaid(store, fields):
    """Add one prepaid record and return it."""
    record = make_record(fields)
    records = _load(store)
    _store(store, records + (record,))
    return record


def update_prepaid(store, prepaid_id, fields):
    """Replace one prepaid record's inputs (the schedule is recomputed on read). Returns the record.
    A record with posted entries cannot be edited, so the posted rows always match the schedule."""
    records = _load(store)
    existing = next((item for item in records if item["prepaid_id"] == prepaid_id), None)
    if existing is None:
        raise PrepaidStoreError(f"No saved prepaid with id {prepaid_id!r}. Nothing was changed.")
    if existing["posted"]:
        raise PrepaidStoreError("This prepaid has posted entries and cannot be edited. Nothing was changed.")
    record = make_record(fields, prepaid_id)
    _store(store, tuple(record if item["prepaid_id"] == prepaid_id else item for item in records))
    return record


def remove_prepaid(store, prepaid_id):
    """Remove one prepaid record that has no posted entries."""
    records = _load(store)
    existing = next((item for item in records if item["prepaid_id"] == prepaid_id), None)
    if existing is None:
        raise PrepaidStoreError(f"No saved prepaid with id {prepaid_id!r}. Nothing was removed.")
    if existing["posted"]:
        raise PrepaidStoreError("This prepaid has posted entries and cannot be removed. Nothing was removed.")
    kept = tuple(item for item in records if item["prepaid_id"] != prepaid_id)
    _store(store, kept)
    return kept


def post_amortization(store, prepaid_id, through_date, *, service, actor=ACTOR):
    """Post one balanced journal per due schedule row (date <= through_date) that is not yet posted.

    Each journal debits the expense account and credits the prepaid account for the row amount,
    posted on the row date, with a deterministic command id:
    uuid5(NAMESPACE_URL, f"aera-prepaid:{company_id}:{prepaid_id}:{row date}").
    Returns {"posted": int, "already_posted": int, "total": Decimal, "command_ids": list}.
    A refusal before any posting saves nothing; a refusal part-way saves the rows already posted.
    A repeat call for the same date posts nothing more.
    """
    if service is None:
        raise PrepaidStoreError("No ledger engine is available. Nothing was posted.")
    day = _iso(through_date, "Through date")
    records = _load(store)
    record = next((item for item in records if item["prepaid_id"] == prepaid_id), None)
    if record is None:
        raise PrepaidStoreError(f"No saved prepaid with id {prepaid_id!r}. Nothing was posted.")
    if not record["prepaid_account_id"]:
        raise PrepaidStoreError("Set the prepaid asset account on this prepaid before posting. "
                                "Nothing was posted.")
    metadata = CompanyStore(store.path).read().metadata
    company_id = metadata["company_id"]
    currency = metadata.get("currency", "USD") or "USD"
    rows = schedule(record)
    posted_dates = list(record["posted"])
    new_dates = []
    command_ids = []
    total = Decimal("0.00")
    already = sum(1 for row in rows if row["date"] <= day and row["date"] in posted_dates)
    raw_controls = load_state(store).get("control_records") or {}
    revision = 1 + sum(1 for entry in raw_controls.get("prepaid_reversals", [])
                       if isinstance(entry, dict) and entry.get("prepaid_id") == prepaid_id)
    suffix = "" if revision == 1 else f"v{revision}:"
    for row in rows:
        if row["date"] > day or row["date"] in posted_dates:
            continue
        command_id = str(uuid5(NAMESPACE_URL,
                               f"aera-prepaid:{company_id}:{prepaid_id}:{suffix}{row['date']}"))
        amount = format(row["amount"], "f")
        description = (f"Prepaid: {record['description']} month {row['month']} of "
                       f"{record['months']}")[:300]
        command = PostingCommand(command_id, company_id, row["date"], currency, description,
                                 (SplitInput(record["expense_account_id"], amount),
                                  SplitInput(record["prepaid_account_id"], "-" + amount)))
        existing = next((p for p in read_postings(store) if p["command_id"] == command_id), None)
        if existing is None:
            try:
                post_and_record(service, store.path, command, actor=actor)
            except (ValueError, PermissionError) as error:
                if new_dates:
                    updated = make_record(dict(record, posted=posted_dates + new_dates), prepaid_id)
                    _store(store, tuple(updated if item["prepaid_id"] == prepaid_id else item
                                        for item in records))
                raise PrepaidStoreError(f"Posting refused for {row['date']}: {error}. "
                                        f"That entry was not posted.") from None
        new_dates.append(row["date"])
        command_ids.append(command_id)
        total += row["amount"]
    if new_dates:
        updated = make_record(dict(record, posted=posted_dates + new_dates), prepaid_id)
        _store(store, tuple(updated if item["prepaid_id"] == prepaid_id else item for item in records))
    return {"posted": len(new_dates), "already_posted": already, "total": total, "command_ids": command_ids}


def _control_history(store, key):
    state = load_state(store)
    raw = state.get("control_records") or {}
    if not isinstance(raw, dict):
        raw = {}
    return list(raw.get(key, []))


def _append_control_history(store, key, entry):
    def mutate(raw):
        if not isinstance(raw, dict):
            raw = {}
        updated = dict(raw)
        updated[key] = list(raw.get(key, [])) + [entry]
        return updated, None

    update_group(store, "control_records", dict, mutate)


def reverse_posted_amortization(store, prepaid_id, *, service, actor=ACTOR,
                                reversal_date=None, reason=""):
    """Reverse every posted schedule row of one prepaid with one balanced journal per row.

    Original rows are kept in the posting history. The reversal command id is derived from the
    company, prepaid id and row date, so a retry returns the existing receipt and never posts twice.
    After a successful reversal the row date is removed from the record's posted list so the schedule
    can be revised and posted again. Each reversal is saved immediately, so a failure part-way keeps
    the rows already reversed and a retry reverses only the rest.
    """
    if service is None:
        raise PrepaidStoreError("No ledger engine is available. Nothing was posted.")
    records = _load(store)
    record = next((item for item in records if item["prepaid_id"] == prepaid_id), None)
    if record is None:
        raise PrepaidStoreError(f"No saved prepaid with id {prepaid_id!r}. Nothing was posted.")
    posted_dates = list(record["posted"])
    if not posted_dates:
        return {"reversed": 0, "total": Decimal("0.00"), "command_ids": [], "dates": []}
    day = _iso(reversal_date or max(posted_dates), "Reversal date")
    metadata = CompanyStore(store.path).read().metadata
    company_id = metadata["company_id"]
    currency = metadata.get("currency", "USD") or "USD"
    rows = {row["date"]: row for row in schedule(record)}
    reversed_dates = []
    command_ids = []
    total = Decimal("0.00")
    existing_postings = {p["command_id"] for p in read_postings(store)}
    raw_controls = load_state(store).get("control_records") or {}
    cycle = 1 + sum(1 for entry in raw_controls.get("prepaid_reversals", [])
                    if isinstance(entry, dict) and entry.get("prepaid_id") == prepaid_id)
    suffix = "" if cycle == 1 else f"v{cycle}:"
    for row_date in posted_dates:
        row = rows.get(row_date)
        if row is None:
            raise PrepaidStoreError(f"Posted date {row_date} is not in the current schedule. "
                                    "Nothing more was posted.")
        command_id = str(uuid5(NAMESPACE_URL,
                               f"aera-prepaid-reversal:{company_id}:{prepaid_id}:{suffix}{row_date}"))
        if command_id not in existing_postings:
            amount = format(row["amount"], "f")
            description = (f"Reversal of prepaid: {record['description']} month {row['month']} "
                           f"of {record['months']}")[:300]
            if reason:
                description = (description + f": {reason}")[:300]
            command = PostingCommand(command_id, company_id, day, currency, description,
                                     (SplitInput(record["prepaid_account_id"], amount),
                                      SplitInput(record["expense_account_id"], "-" + amount)))
            try:
                post_and_record(service, store.path, command, actor=actor)
            except (ValueError, PermissionError) as error:
                raise PrepaidStoreError(f"Reversal refused for {row_date}: {error}. "
                                        "That entry was not reversed.") from None
            existing_postings.add(command_id)
        remaining = [item for item in posted_dates if item != row_date and item not in reversed_dates]
        updated = make_record(dict(record, posted=remaining), prepaid_id)
        _store(store, tuple(updated if item["prepaid_id"] == prepaid_id else item
                            for item in _load(store)))
        reversed_dates.append(row_date)
        command_ids.append(command_id)
        total += row["amount"]
    _append_control_history(store, "prepaid_reversals", {
        "prepaid_id": prepaid_id, "dates": list(reversed_dates), "command_ids": list(command_ids),
        "reversal_date": day, "reason": reason, "actor": actor, "total": format(total, "f")})
    return {"reversed": len(reversed_dates), "total": total, "command_ids": command_ids,
            "dates": reversed_dates}


def revise_prepaid(store, prepaid_id, fields, *, service, actor=ACTOR, reason=""):
    """Change a prepaid's inputs, reversing any posted rows first. Needs a reason and a ledger
    service when rows were posted. The old and new inputs and the reversal are retained in the
    control record history. Refusals before any posting save nothing."""
    if not isinstance(reason, str) or not reason.strip():
        raise PrepaidStoreError("A prepaid schedule change needs a reason. Nothing was changed.")
    records = _load(store)
    existing = next((item for item in records if item["prepaid_id"] == prepaid_id), None)
    if existing is None:
        raise PrepaidStoreError(f"No saved prepaid with id {prepaid_id!r}. Nothing was changed.")
    make_record(fields, prepaid_id)  # validate the new inputs before any reversal is posted
    reversal = None
    if existing["posted"]:
        if service is None:
            raise PrepaidStoreError("No ledger engine is available to reverse posted rows. "
                                    "Nothing was changed.")
        reversal = reverse_posted_amortization(store, prepaid_id, service=service, actor=actor,
                                                reason=reason)
    updated = update_prepaid(store, prepaid_id, fields)
    saved_reversal = None
    if reversal is not None:
        saved_reversal = dict(reversal, total=format(reversal["total"], "f"))
    _append_control_history(store, "prepaid_revisions", {
        "prepaid_id": prepaid_id, "old": _encode((existing,))[0], "new": _encode((updated,))[0],
        "reason": reason.strip(), "actor": actor, "reversal": saved_reversal})
    return updated
