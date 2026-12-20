"""Accrued expense schedules and idempotent posting, saved in records group control_records.

An accrual is an addition (the expense and liability) with a schedule of monthly releases. Each
release debits the liability and credits the expense. Reversals negate posted releases. All
posting goes through the common posting boundary (post_and_record). No rate or tax rule is built in.
"""
from datetime import date
from decimal import Decimal, InvalidOperation
from uuid import NAMESPACE_URL, uuid4, uuid5

from aera.company_records import load_state, update_group
from aera.models import PostingCommand, SplitInput
from aera.postings import post_and_record, read_postings
from aera.schedules import Release, ScheduleError, accrual_schedule, accrual_tie_out
from aera.storage import CompanyStore

CENT = Decimal("0.01")
ACTOR = "aera-accruals"
FIELDS = ("accrual_id", "description", "amount", "start_period", "months", "expense_account_id",
          "liability_account_id", "posted")


class AccrualStoreError(ValueError):
    """Refused with a reason. Nothing more was written when this is raised."""


def _text(value, label, limit=200, *, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise AccrualStoreError(f"{label} must be text.")
    text = value.strip()
    if required and not text:
        raise AccrualStoreError(f"{label} is required.")
    if len(text) > limit:
        raise AccrualStoreError(f"{label} must be at most {limit} characters.")
    return text


def _amount(value):
    if isinstance(value, bool):
        raise AccrualStoreError("Amount must be positive with at most two decimal places.")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise AccrualStoreError("Amount must be positive with at most two decimal places.") from None
    if not number.is_finite() or number <= 0 or number.as_tuple().exponent < -2:
        raise AccrualStoreError("Amount must be positive with at most two decimal places.")
    return number.quantize(CENT)


def _period(value, label):
    if not isinstance(value, str) or len(value.strip()) != 7:
        raise AccrualStoreError(f"{label} must be YYYY-MM.")
    text = value.strip()
    try:
        year, month = (int(part) for part in text.split("-"))
    except ValueError:
        raise AccrualStoreError(f"{label} must be YYYY-MM.") from None
    if not 1 <= month <= 12 or year < 1900 or year > 2200:
        raise AccrualStoreError(f"{label} must be YYYY-MM.")
    return f"{year:04d}-{month:02d}"


def _months(value):
    if isinstance(value, bool):
        raise AccrualStoreError("Months must be a whole number from 1 to 120.")
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise AccrualStoreError("Months must be a whole number from 1 to 120.") from None
    if str(value).strip() != str(number) or not 1 <= number <= 120:
        raise AccrualStoreError("Months must be a whole number from 1 to 120.")
    return number


def _period_end(period):
    year, month = (int(part) for part in period.split("-"))
    following = date(year + (1 if month == 12 else 0), 1 if month == 12 else month + 1, 1)
    return date.fromordinal(following.toordinal() - 1).isoformat()


def make_accrual(fields, accrual_id=None):
    if not isinstance(fields, dict):
        raise AccrualStoreError("An accrual record must be an object.")
    posted = fields.get("posted", [])
    if not isinstance(posted, (list, tuple)):
        raise AccrualStoreError("Posted periods must be a list of YYYY-MM.")
    return {
        "accrual_id": accrual_id or str(uuid4().hex),
        "description": _text(fields.get("description"), "Description", required=True),
        "amount": _amount(fields.get("amount")),
        "start_period": _period(fields.get("start_period"), "Start period"),
        "months": _months(fields.get("months")),
        "expense_account_id": _text(fields.get("expense_account_id"), "Expense account", 128,
                                    required=True),
        "liability_account_id": _text(fields.get("liability_account_id"), "Liability account", 128,
                                      required=True),
        "posted": sorted({_period(item, "Posted period") for item in posted}),
    }


def _encode(record):
    item = {key: record[key] for key in FIELDS if key not in ("amount", "months")}
    item["amount"] = format(record["amount"], "f")
    item["months"] = record["months"]
    item["posted"] = list(record["posted"])
    return item


def _decode(raw):
    if not isinstance(raw, list):
        raise AccrualStoreError("saved accruals are not a list")
    records = []
    seen = set()
    for item in raw:
        if not isinstance(item, dict) or set(item) != set(FIELDS):
            raise AccrualStoreError("a saved accrual has missing or unknown fields")
        record = make_accrual(item, item.get("accrual_id"))
        if _encode(record) != item:
            raise AccrualStoreError("a saved accrual is not normalized")
        if record["accrual_id"] in seen:
            raise AccrualStoreError("saved accruals contain a duplicate id")
        seen.add(record["accrual_id"])
        records.append(record)
    return tuple(records)


def _raw(store):
    raw = load_state(store).get("control_records") or {}
    if not isinstance(raw, dict):
        raise AccrualStoreError("saved control records are damaged")
    return dict(raw)


def _save_records(store, records, extra=None):
    raw = _raw(store)
    raw["accruals"] = [_encode(record) for record in records]
    if extra:
        for key, entry in extra.items():
            raw[key] = list(raw.get(key, [])) + [entry]
    update_group(store, "control_records", dict, lambda _old: (raw, None))


def list_accruals(store):
    return _decode(_raw(store).get("accruals", []))


def schedule_for(record):
    try:
        rows = accrual_schedule(record["amount"], record["start_period"], record["months"])
    except ScheduleError as error:
        raise AccrualStoreError(str(error)) from None
    posted = set(record["posted"])
    return tuple({"period": row.period, "date": _period_end(row.period), "amount": row.amount,
                  "posted": row.period in posted} for row in rows)


def add_accrual(store, fields):
    record = make_accrual(fields)
    records = list_accruals(store)
    if any(item["accrual_id"] == record["accrual_id"] for item in records):
        raise AccrualStoreError("an accrual with that id already exists")
    _save_records(store, list(records) + [record])
    return record


def tie_out(store, accrual_id, *, released_periods=None):
    record = next((item for item in list_accruals(store) if item["accrual_id"] == accrual_id), None)
    if record is None:
        raise AccrualStoreError(f"No saved accrual with id {accrual_id!r}.")
    rows = [Release(item["period"], item["amount"]) for item in schedule_for(record)]
    released = record["posted"] if released_periods is None else released_periods
    try:
        return accrual_tie_out(record["amount"], rows, released)
    except ScheduleError as error:
        raise AccrualStoreError(str(error)) from None


def post_addition(store, accrual_id, *, service, actor=ACTOR, posted_on=None):
    """Post the accrual addition (Dr expense / Cr liability) once, idempotently."""
    if service is None:
        raise AccrualStoreError("No ledger engine is available. Nothing was posted.")
    records = list_accruals(store)
    existing = next((item for item in records if item["accrual_id"] == accrual_id), None)
    if existing is None:
        raise AccrualStoreError(f"No saved accrual with id {accrual_id!r}. Nothing was posted.")
    metadata = CompanyStore(store.path).read().metadata
    company_id = metadata["company_id"]
    currency = metadata.get("currency", "USD") or "USD"
    command_id = str(uuid5(NAMESPACE_URL, f"aera-accrual-addition:{company_id}:{accrual_id}"))
    additions = list(_raw(store).get("accrual_additions", []))
    prior = next((r for r in additions if r.get("accrual_id") == accrual_id), None)
    if prior is not None:
        return prior
    day = posted_on or (existing["start_period"] + "-01")
    try:
        date.fromisoformat(day)
    except (TypeError, ValueError):
        raise AccrualStoreError("Addition date must be YYYY-MM-DD.") from None
    amount = format(existing["amount"], "f")
    command = PostingCommand(command_id, company_id, day, currency,
                             f"Accrual addition: {existing['description']}"[:300],
                             (SplitInput(existing["expense_account_id"], amount),
                              SplitInput(existing["liability_account_id"], "-" + amount)))
    if not any(p["command_id"] == command_id for p in read_postings(store)):
        try:
            post_and_record(service, store.path, command, actor=actor)
        except (ValueError, PermissionError) as error:
            raise AccrualStoreError(f"Addition refused: {error}. Nothing was posted.") from None
    record = {"accrual_id": accrual_id, "command_id": command_id, "posted_on": day,
              "amount": amount, "actor": actor}
    _save_records(store, records, extra={"accrual_additions": record})
    return record


def post_accrual(store, accrual_id, through_period, *, service, actor=ACTOR):
    """Post one balanced release journal per due period not yet posted, idempotently.
    The accrual addition must be posted first so releases cannot exist without a source entry."""
    if service is None:
        raise AccrualStoreError("No ledger engine is available. Nothing was posted.")
    through = _period(through_period, "Through period")
    records = list_accruals(store)
    existing = next((item for item in records if item["accrual_id"] == accrual_id), None)
    if existing is None:
        raise AccrualStoreError(f"No saved accrual with id {accrual_id!r}. Nothing was posted.")
    metadata = CompanyStore(store.path).read().metadata
    company_id = metadata["company_id"]
    currency = metadata.get("currency", "USD") or "USD"
    addition_id = str(uuid5(NAMESPACE_URL, f"aera-accrual-addition:{company_id}:{accrual_id}"))
    if not any(p["command_id"] == addition_id for p in read_postings(store)):
        raise AccrualStoreError("Post the accrual addition before posting its releases. "
                                "Nothing was posted.")
    rows = schedule_for(existing)
    posted = list(existing["posted"])
    command_ids = []
    new_periods = []
    total = Decimal("0.00")
    already = sum(1 for row in rows if row["period"] <= through and row["period"] in posted)
    for row in rows:
        if row["period"] > through or row["period"] in posted:
            continue
        command_id = str(uuid5(NAMESPACE_URL,
                               f"aera-accrual:{company_id}:{accrual_id}:{row['period']}"))
        amount = format(row["amount"], "f")
        description = (f"Accrual release: {existing['description']} {row['period']}")[:300]
        command = PostingCommand(command_id, company_id, row["date"], currency, description,
                                 (SplitInput(existing["liability_account_id"], amount),
                                  SplitInput(existing["expense_account_id"], "-" + amount)))
        if not any(p["command_id"] == command_id for p in read_postings(store)):
            try:
                post_and_record(service, store.path, command, actor=actor)
            except (ValueError, PermissionError) as error:
                if new_periods:
                    updated = make_accrual(dict(existing, posted=posted + new_periods), accrual_id)
                    _save_records(store, [updated if item["accrual_id"] == accrual_id else item
                                          for item in list_accruals(store)])
                raise AccrualStoreError(f"Posting refused for {row['period']}: {error}. "
                                        "That period was not posted.") from None
        posted.append(row["period"])
        new_periods.append(row["period"])
        command_ids.append(command_id)
        total += row["amount"]
    if new_periods:
        updated = make_accrual(dict(existing, posted=posted), accrual_id)
        _save_records(store, [updated if item["accrual_id"] == accrual_id else item
                              for item in list_accruals(store)])
    return {"posted": len(new_periods), "already_posted": already, "total": total,
            "command_ids": command_ids, "periods": new_periods}


def reverse_posted_accrual(store, accrual_id, *, service, actor=ACTOR, reversal_date=None,
                           reason=""):
    """Reverse posted accrual releases idempotently and clear them from the posted list."""
    if service is None:
        raise AccrualStoreError("No ledger engine is available. Nothing was posted.")
    records = list_accruals(store)
    existing = next((item for item in records if item["accrual_id"] == accrual_id), None)
    if existing is None:
        raise AccrualStoreError(f"No saved accrual with id {accrual_id!r}. Nothing was posted.")
    posted = list(existing["posted"])
    if not posted:
        return {"reversed": 0, "total": Decimal("0.00"), "command_ids": [], "periods": []}
    metadata = CompanyStore(store.path).read().metadata
    company_id = metadata["company_id"]
    currency = metadata.get("currency", "USD") or "USD"
    rows = {row["period"]: row for row in schedule_for(existing)}
    day = reversal_date or _period_end(max(posted))
    try:
        date.fromisoformat(day)
    except (TypeError, ValueError):
        raise AccrualStoreError("Reversal date must be YYYY-MM-DD.") from None
    reversed_periods = []
    command_ids = []
    total = Decimal("0.00")
    known = {p["command_id"] for p in read_postings(store)}
    for period in posted:
        row = rows[period]
        command_id = str(uuid5(NAMESPACE_URL,
                               f"aera-accrual-reversal:{company_id}:{accrual_id}:{period}"))
        if command_id not in known:
            amount = format(row["amount"], "f")
            description = (f"Reversal of accrual release: {existing['description']} {period}")[:300]
            if reason:
                description = (description + f": {reason}")[:300]
            command = PostingCommand(command_id, company_id, day, currency, description,
                                     (SplitInput(existing["expense_account_id"], amount),
                                      SplitInput(existing["liability_account_id"], "-" + amount)))
            try:
                post_and_record(service, store.path, command, actor=actor)
            except (ValueError, PermissionError) as error:
                raise AccrualStoreError(f"Reversal refused for {period}: {error}. "
                                        "That period was not reversed.") from None
            known.add(command_id)
        remaining = [item for item in posted if item != period and item not in reversed_periods]
        updated = make_accrual(dict(existing, posted=remaining), accrual_id)
        _save_records(store, [updated if item["accrual_id"] == accrual_id else item
                              for item in list_accruals(store)])
        reversed_periods.append(period)
        command_ids.append(command_id)
        total += row["amount"]
    _save_records(store, list_accruals(store), extra={"accrual_reversals": {
        "accrual_id": accrual_id, "periods": list(reversed_periods), "command_ids": list(command_ids),
        "reversal_date": day, "reason": reason, "actor": actor, "total": format(total, "f")}})
    return {"reversed": len(reversed_periods), "total": total, "command_ids": command_ids,
            "periods": reversed_periods}
