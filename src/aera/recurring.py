"""Memorized / recurring transactions: records group "recurring".

A template holds a name, a description, balanced signed lines (account_id, exact decimal string),
a frequency and the next date. Templates are stored as a validated list of plain dicts in the
company file. Entering one occurrence posts through aera.postings.post_and_record, which uses the
common CompanyService.post boundary; nothing here writes a ledger directly.

The command id of an occurrence is derived from the template id and the occurrence date, so a
retry of the same date adds no posting and does not advance the schedule again. Refusals raise
RecurringError and write nothing.
"""
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from uuid import NAMESPACE_URL, uuid4, uuid5

from aera.company_records import load_state, update_group
from aera.models import PostingCommand, SplitInput
from aera.postings import post_and_record, read_postings
from aera.storage import CompanyStore

GROUP = "recurring"
FREQUENCIES = ("weekly", "monthly", "quarterly", "yearly")
FREQUENCY_LABELS = {"weekly": "Weekly", "monthly": "Monthly", "quarterly": "Quarterly",
                    "yearly": "Yearly"}
FIELDS = ("template_id", "name", "description", "lines", "frequency", "next_date", "last_entered", "paused")
MAX_LINES = 50
NO_ENGINE = ("Posting needs the native GnuCash engine, which is not configured "
             "(AERA_GNUCASH_PYTHON). Nothing was posted.")


class RecurringError(ValueError):
    """Refused with a reason. Nothing was written when this is raised."""


def _iso_date(value, label, *, allow_empty=False):
    if allow_empty and value in (None, ""):
        return ""
    if not isinstance(value, str):
        raise RecurringError(f"{label} must be a date (YYYY-MM-DD). Nothing was saved.")
    text = value.strip()
    try:
        return date.fromisoformat(text).isoformat() if len(text) == 10 else _bad_date(label)
    except ValueError:
        return _bad_date(label)


def _bad_date(label):
    raise RecurringError(f"{label} must be a real date (YYYY-MM-DD). Nothing was saved.")


def _text(value, label, limit):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise RecurringError(f"{label} is required and must be at most {limit} characters. "
                             "Nothing was saved.")
    return value.strip()


def _id(value, label):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 128:
        raise RecurringError(f"{label} is required and must be at most 128 characters.")
    return value.strip()


def _amount(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise RecurringError("Each line amount must be a decimal number. Nothing was saved.")
    try:
        number = Decimal(str(value).strip())
    except InvalidOperation:
        raise RecurringError(f"Line amount {value!r} is not a number. Nothing was saved.") from None
    if not number.is_finite():
        raise RecurringError("Each line amount must be finite. Nothing was saved.")
    if number == 0:
        raise RecurringError("A template line amount cannot be zero. Nothing was saved.")
    if number.as_tuple().exponent < -2:
        raise RecurringError("A template line amount can have at most two decimal places. "
                             "Nothing was saved.")
    return number.quantize(Decimal("0.01"))


def _lines(raw):
    if not isinstance(raw, (list, tuple)) or not raw:
        raise RecurringError("A template needs at least one line. Nothing was saved.")
    if len(raw) > MAX_LINES:
        raise RecurringError(f"A template can have at most {MAX_LINES} lines. Nothing was saved.")
    lines = []
    total = Decimal("0")
    for index, item in enumerate(raw, start=1):
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise RecurringError(f"Line {index} must be an account and an amount. Nothing was saved.")
        account_id = _id(item[0], f"Line {index} account")
        amount = _amount(item[1])
        lines.append([account_id, format(amount, "f")])
        total += amount
    if total != 0:
        raise RecurringError(f"Template lines must balance to zero; they differ by {abs(total)}. "
                             "Nothing was saved.")
    return lines


def _clean(fields, *, template_id=None, last_entered="", default_paused=False):
    if not isinstance(fields, dict):
        raise RecurringError("Template fields must be an object. Nothing was saved.")
    frequency = fields.get("frequency")
    if frequency not in FREQUENCIES:
        raise RecurringError(f"Frequency must be one of {', '.join(FREQUENCIES)}. Nothing was saved.")
    paused = fields.get("paused", default_paused)
    if not isinstance(paused, bool):
        raise RecurringError("Paused must be true or false. Nothing was saved.")
    return {
        "template_id": template_id or str(uuid4()),
        "name": _text(fields.get("name"), "Name", 120),
        "description": _text(fields.get("description"), "Description", 300),
        "lines": _lines(fields.get("lines")),
        "frequency": frequency,
        "next_date": _iso_date(fields.get("next_date"), "Next date"),
        "last_entered": last_entered,
        "paused": paused,
    }


def _validate_saved(raw):
    """Check one saved template dict and return a normalized copy."""
    if not isinstance(raw, dict) or set(raw) != set(FIELDS):
        raise RecurringError("A saved recurring template has missing or unknown fields.")
    last = _iso_date(raw["last_entered"], "Last entered", allow_empty=True)
    return _clean(raw, template_id=_id(raw["template_id"], "Template id"), last_entered=last)


def list_templates(store):
    """Saved templates in saved order. Empty when none are saved. A damaged saved list is refused."""
    raw = load_state(store).get(GROUP, [])
    if not isinstance(raw, list):
        raise RecurringError("Saved recurring templates are not a list.")
    templates = [_validate_saved(item) for item in raw]
    if len({t["template_id"] for t in templates}) != len(templates):
        raise RecurringError("Saved recurring templates contain a duplicate template id.")
    return templates


def _save(store, templates):
    update_group(store, GROUP, list, lambda _old: (templates, None))


def _find(templates, template_id):
    for item in templates:
        if item["template_id"] == template_id:
            return item
    raise RecurringError(f"No saved template with id {template_id!r}. Nothing was changed.")


def create_template(store, fields):
    """Validate and save a new template. Returns the saved template."""
    clean = _clean(fields)
    templates = list_templates(store)
    templates.append(clean)
    _save(store, templates)
    return dict(clean)


def update_template(store, template_id, fields):
    """Replace a template's fields, keeping last_entered. A missing paused value keeps the saved one."""
    templates = list_templates(store)
    current = _find(templates, template_id)
    merged = dict(fields) if isinstance(fields, dict) else fields
    if isinstance(merged, dict):
        merged.setdefault("paused", current["paused"])
    clean = _clean(merged, template_id=template_id, last_entered=current["last_entered"])
    updated = [clean if item["template_id"] == template_id else item for item in templates]
    _save(store, updated)
    return dict(clean)


def delete_template(store, template_id):
    """Remove one template. Refuses a missing id. Returns the remaining templates."""
    templates = list_templates(store)
    _find(templates, template_id)
    kept = [item for item in templates if item["template_id"] != template_id]
    _save(store, kept)
    return [dict(item) for item in kept]


def set_paused(store, template_id, paused):
    """Pause or resume a template. Returns the updated template."""
    if not isinstance(paused, bool):
        raise RecurringError("Paused must be true or false. Nothing was saved.")
    templates = list_templates(store)
    current = _find(templates, template_id)
    current["paused"] = paused
    _save(store, templates)
    return dict(current)


def advance_date(date_text, frequency):
    """The next occurrence after date_text. Monthly, quarterly and yearly clamp the day to the last day of the
    target month (Jan 31 monthly -> Feb 28 or 29)."""
    if frequency not in FREQUENCIES:
        raise RecurringError(f"Frequency must be one of {', '.join(FREQUENCIES)}.")
    start = date.fromisoformat(_iso_date(date_text, "Date"))
    if frequency == "weekly":
        return (start + timedelta(days=7)).isoformat()
    months = {"monthly": 1, "quarterly": 3, "yearly": 12}[frequency]
    index = start.year * 12 + (start.month - 1) + months
    year, month = divmod(index, 12)
    month += 1
    day = min(start.day, monthrange(year, month)[1])
    return date(year, month, day).isoformat()


def due_templates(store, as_of):
    """Active templates whose next date is on or before as_of, earliest first."""
    anchor = _iso_date(as_of, "As-of date")
    due = [item for item in list_templates(store) if not item["paused"] and item["next_date"] <= anchor]
    return sorted(due, key=lambda item: (item["next_date"], item["name"].lower(), item["template_id"]))


def enter_now(store, service, template_id, *, posted_on=None, actor):
    """Post one occurrence of a template through the common posting path and advance its next date.

    The occurrence date is posted_on, or the template's next_date when posted_on is None. The command id
    is derived from the template id and the occurrence date, so a retry of the same date adds nothing and
    changes nothing. Returns {receipt, command_id, posted_on, next_date, replayed}.
    """
    if not isinstance(actor, str) or not actor.strip():
        raise RecurringError("An actor is required to post. Nothing was posted.")
    templates = list_templates(store)
    template = _find(templates, template_id)
    occurrence = template["next_date"] if posted_on in (None, "") else _iso_date(posted_on, "Posting date")
    if template["paused"]:
        raise RecurringError(f"Template {template['name']!r} is paused. Nothing was posted.")
    command_id = str(uuid5(NAMESPACE_URL, f"aera-recurring:{template_id}:{occurrence}"))
    if any(p["command_id"] == command_id for p in read_postings(store)):
        return {"receipt": None, "command_id": command_id, "posted_on": occurrence,
                "next_date": template["next_date"], "replayed": True}
    if service is None:
        raise RecurringError(NO_ENGINE)
    metadata = CompanyStore(store.path).read().metadata
    command = PostingCommand(
        command_id, metadata["company_id"], occurrence, metadata.get("currency", "USD"),
        template["description"],
        tuple(SplitInput(account_id, amount) for account_id, amount in template["lines"]))
    try:
        receipt = post_and_record(service, store.path, command, actor=actor)
    except (ValueError, PermissionError) as error:
        raise RecurringError(f"Posting refused: {error}. Nothing was posted.") from None
    candidate = advance_date(occurrence, template["frequency"])
    next_date = max(template["next_date"], candidate)
    template["next_date"] = next_date
    template["last_entered"] = occurrence
    _save(store, templates)
    return {"receipt": receipt, "command_id": command_id, "posted_on": occurrence,
            "next_date": next_date, "replayed": False}
