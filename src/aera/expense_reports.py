"""Employee expense reports with an approval workflow, saved in records group "expense_reports".

Records only unless post_reimbursement is called with a ledger service. A report holds the employee
name typed by the user (separate from the HR directory), a purpose, a date and one or more expense
lines whose exact sum is the total; each line may name an expense account and the report a payment
account. Reports move through draft, submitted, approved or refused, and reimbursed. Approving or
marking reimbursed does not pay anyone. post_reimbursement posts one balanced journal (debit each
line account, credit the payment account) and marks the report reimbursed with a deterministic
command id; a repeat adds nothing. Numbers are ER-0001, ER-0002, ... and are never reused because
the counter is saved. Every refusal raises ExpenseReportError and writes nothing.
"""
import csv
import io
from datetime import date
from decimal import Decimal, InvalidOperation
from uuid import NAMESPACE_URL, uuid4, uuid5

from aera.company_records import load_state, update_group
from aera.models import PostingCommand, SplitInput
from aera.postings import post_and_record
from aera.storage import CompanyStore

GROUP = "expense_reports"
PREFIX = "ER"
ACTOR = "aera-expense-reports"
STATUSES = ("draft", "submitted", "approved", "refused", "reimbursed")
FIELDS = ("report_id", "number", "employee", "purpose", "date", "lines", "total", "status",
          "submitted_on", "approved_on", "refused_on", "reimbursement_date", "reimbursement_ref", "note",
          "payment_account_id", "posted", "command_id", "posted_on")
_LEGACY_FIELDS = ("report_id", "number", "employee", "purpose", "date", "lines", "total", "status",
                  "submitted_on", "approved_on", "refused_on", "reimbursement_date", "reimbursement_ref",
                  "note")
LINE_FIELDS = ("date", "category", "description", "amount", "account_id")
_LEGACY_LINE_FIELDS = ("date", "category", "description", "amount")
CENT = Decimal("0.01")
MAX_LINES = 100


class ExpenseReportError(ValueError):
    """Refused with a reason. Nothing was written when this is raised."""


def _text(value, label, limit=200, *, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ExpenseReportError(f"{label} must be text.")
    text = value.strip()
    if required and not text:
        raise ExpenseReportError(f"{label} is required.")
    if len(text) > limit:
        raise ExpenseReportError(f"{label} must be at most {limit} characters.")
    return text


def _iso(value, label, *, required=True):
    text = "" if value is None else value
    if not isinstance(text, str):
        raise ExpenseReportError(f"{label} must be an ISO date (YYYY-MM-DD).")
    text = text.strip()
    if not text:
        if required:
            raise ExpenseReportError(f"{label} is required.")
        return ""
    try:
        if len(text) != 10:
            raise ValueError
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise ExpenseReportError(f"{label} must be a real date (YYYY-MM-DD).") from None


def _amount(value, label):
    if isinstance(value, bool):
        raise ExpenseReportError(f"{label} must be a positive money amount with at most two decimal places.")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise ExpenseReportError(
            f"{label} must be a positive money amount with at most two decimal places.") from None
    if not number.is_finite() or number <= 0 or number.as_tuple().exponent < -2:
        raise ExpenseReportError(f"{label} must be a positive money amount with at most two decimal places.")
    return number.quantize(CENT)


def _lines(raw):
    if not isinstance(raw, (list, tuple)) or not raw:
        raise ExpenseReportError("Add at least one expense line to the report.")
    if len(raw) > MAX_LINES:
        raise ExpenseReportError(f"A report can have at most {MAX_LINES} lines.")
    lines = []
    total = Decimal("0.00")
    for entry in raw:
        if not isinstance(entry, dict) or set(entry) not in (set(LINE_FIELDS), set(_LEGACY_LINE_FIELDS)):
            raise ExpenseReportError("Each line needs a date, category, description and amount.")
        day = _iso(entry["date"], "Line date")
        category = _text(entry["category"], "Line category", 100, required=True)
        description = _text(entry["description"], "Line description", 300)
        money = _amount(entry["amount"], f"Amount for {category!r}")
        account_id = _text(entry.get("account_id"), "Line account", 128)
        lines.append({"date": day, "category": category, "description": description,
                      "amount": format(money, "f"), "account_id": account_id})
        total += money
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


def _workflow_dates(status, submitted_on, approved_on, refused_on, reimbursement_date):
    """Check the workflow dates match the status so damaged saved data cannot slip through."""
    if status == "draft":
        if submitted_on or approved_on or refused_on or reimbursement_date:
            raise ExpenseReportError("A draft report cannot have workflow dates.")
    elif status == "submitted":
        if not submitted_on or approved_on or refused_on or reimbursement_date:
            raise ExpenseReportError("A submitted report needs only a submitted date.")
    elif status == "approved":
        if not submitted_on or not approved_on or refused_on or reimbursement_date:
            raise ExpenseReportError("An approved report needs submitted and approved dates.")
    elif status == "refused":
        if not submitted_on or not refused_on or approved_on or reimbursement_date:
            raise ExpenseReportError("A refused report needs submitted and refused dates.")
    elif status == "reimbursed":
        if not submitted_on or not approved_on or not reimbursement_date or refused_on:
            raise ExpenseReportError("A reimbursed report needs submitted, approved and reimbursement dates.")
    if reimbursement_date and (not approved_on or approved_on > reimbursement_date):
        raise ExpenseReportError("The reimbursement date cannot be before the approval date.")


def make_report(store, fields, report_id=None, number=None):
    """Validate inputs and return one normalized report record (not saved)."""
    if not isinstance(fields, dict):
        raise ExpenseReportError("Expense report fields must be an object.")
    status = fields.get("status", "draft")
    if status not in STATUSES:
        raise ExpenseReportError(f"Status must be one of: {', '.join(STATUSES)}.")
    lines, total = _lines(fields.get("lines"))
    if fields.get("total") not in (None, ""):
        supplied = _amount(fields.get("total"), "Total")
        if supplied != total:
            raise ExpenseReportError(f"Total {supplied} does not match the line sum {total}.")
    clean_number = number
    if clean_number is not None:
        clean_number = _text(clean_number, "Report number", 40, required=True)
        tail = clean_number[len(PREFIX) + 1:]
        if not clean_number.startswith(PREFIX + "-") or not tail.isdigit():
            raise ExpenseReportError(f"Report number must look like {PREFIX}-0001.")
    dates = {
        "submitted_on": _iso(fields.get("submitted_on"), "Submitted date", required=False),
        "approved_on": _iso(fields.get("approved_on"), "Approved date", required=False),
        "refused_on": _iso(fields.get("refused_on"), "Refused date", required=False),
        "reimbursement_date": _iso(fields.get("reimbursement_date"), "Reimbursement date", required=False),
    }
    _workflow_dates(status, dates["submitted_on"], dates["approved_on"], dates["refused_on"],
                    dates["reimbursement_date"])
    posted = fields.get("posted", False)
    if type(posted) is not bool:
        raise ExpenseReportError("Posted must be true or false.")
    command_id = _text(fields.get("command_id"), "Posting command", 128)
    posted_on = _iso(fields.get("posted_on"), "Posted date", required=False)
    if posted:
        if not command_id or not posted_on:
            raise ExpenseReportError("A posted report needs a posting command and date.")
        if status != "reimbursed" or dates["reimbursement_date"] != posted_on:
            raise ExpenseReportError("A posted report must be reimbursed on its posted date.")
    elif command_id or posted_on:
        raise ExpenseReportError("A report that is not posted cannot have posting details.")
    return {
        "report_id": report_id or str(uuid4().hex),
        "number": clean_number,
        "employee": _text(fields.get("employee"), "Employee", 200, required=True),
        "purpose": _text(fields.get("purpose"), "Purpose", 200, required=True),
        "date": _iso(fields.get("date"), "Report date"),
        "lines": lines,
        "total": format(total, "f"),
        "status": status,
        "submitted_on": dates["submitted_on"],
        "approved_on": dates["approved_on"],
        "refused_on": dates["refused_on"],
        "reimbursement_date": dates["reimbursement_date"],
        "reimbursement_ref": _text(fields.get("reimbursement_ref"), "Reimbursement reference", 100),
        "note": _text(fields.get("note"), "Note", 500),
        "payment_account_id": _text(fields.get("payment_account_id"), "Payment account", 128),
        "posted": posted,
        "command_id": command_id,
        "posted_on": posted_on,
    }


def _read(store):
    """(saved reports, next number counter). A plain list without a counter derives it."""
    raw = load_state(store).get(GROUP)
    if raw is None:
        return [], 1
    next_number = None
    if isinstance(raw, dict):
        if set(raw) - {"reports", "next_number"} or "reports" not in raw:
            raise ExpenseReportError("Saved expense reports have an unexpected shape.")
        data = raw["reports"]
        next_number = raw.get("next_number")
        if next_number is not None and (isinstance(next_number, bool) or not isinstance(next_number, int)
                                        or next_number < 1):
            raise ExpenseReportError("Saved expense reports have a damaged number counter.")
    elif isinstance(raw, list):
        data = raw
    else:
        raise ExpenseReportError("Saved expense reports have an unexpected shape.")
    if not isinstance(data, list):
        raise ExpenseReportError("Saved expense reports have an unexpected shape.")
    out = []
    seen_ids, seen_numbers = set(), set()
    for item in data:
        if not isinstance(item, dict) or set(item) not in (set(FIELDS), set(_LEGACY_FIELDS)):
            raise ExpenseReportError("A saved expense report has missing or unknown fields.")
        if not isinstance(item["lines"], list):
            raise ExpenseReportError("A saved expense report has damaged lines.")
        for line in item["lines"]:
            if not isinstance(line, dict) or set(line) not in (set(LINE_FIELDS), set(_LEGACY_LINE_FIELDS)):
                raise ExpenseReportError("A saved expense report has damaged lines.")
        for key in ("report_id", "number", "employee", "purpose", "date", "total", "status",
                    "submitted_on", "approved_on", "refused_on", "reimbursement_date",
                    "reimbursement_ref", "note"):
            if not isinstance(item[key], str):
                raise ExpenseReportError("A saved expense report has a damaged field.")
        data_item = dict(item)
        data_item.setdefault("payment_account_id", "")
        data_item.setdefault("posted", False)
        data_item.setdefault("command_id", "")
        data_item.setdefault("posted_on", "")
        data_item["lines"] = [dict(line, account_id=line.get("account_id", "")) for line in item["lines"]]
        for key in ("payment_account_id", "command_id", "posted_on"):
            if not isinstance(data_item[key], str):
                raise ExpenseReportError("A saved expense report has a damaged field.")
        if type(data_item["posted"]) is not bool:
            raise ExpenseReportError("A saved expense report has a damaged posted flag.")
        if not item["report_id"] or item["report_id"] in seen_ids:
            raise ExpenseReportError("Saved expense reports contain a missing or duplicate id.")
        tail = item["number"][len(PREFIX) + 1:]
        if not item["number"].startswith(PREFIX + "-") or not tail.isdigit():
            raise ExpenseReportError("A saved expense report has a damaged number.")
        if item["number"] in seen_numbers:
            raise ExpenseReportError("Saved expense reports contain a duplicate number.")
        seen_ids.add(item["report_id"])
        seen_numbers.add(item["number"])
        try:
            record = make_report(store, {key: data_item[key] for key in FIELDS
                                         if key not in ("report_id", "number")},
                                 item["report_id"], item["number"])
        except ExpenseReportError as error:
            raise ExpenseReportError(f"Saved expense report damaged: {error}") from None
        if record["lines"] != data_item["lines"]:
            raise ExpenseReportError("Saved expense report damaged: line amounts are not normalized.")
        for key in ("employee", "purpose", "date", "total", "status", "submitted_on", "approved_on",
                    "refused_on", "reimbursement_date", "reimbursement_ref", "note", "payment_account_id",
                    "posted", "command_id", "posted_on"):
            if record[key] != data_item[key]:
                raise ExpenseReportError(f"Saved expense report damaged: {key} is not normalized.")
        out.append(record)
    highest = _highest_number(out)
    if next_number is None:
        next_number = highest + 1
    elif next_number <= highest:
        raise ExpenseReportError("Saved expense reports have a damaged number counter.")
    return out, next_number


def _save(store, reports, next_number):
    update_group(store, GROUP, lambda: {"reports": []},
                 lambda _old: ({"reports": reports, "next_number": next_number}, None))


def list_reports(store):
    """Saved expense reports in saved order."""
    return _read(store)[0]


def get_report(store, report_id):
    for record in list_reports(store):
        if record["report_id"] == report_id:
            return record
    raise ExpenseReportError(f"No saved expense report with id {report_id!r}.")


def create_report(store, fields):
    """Save one new draft report and return it. Numbers are sequential and never reused."""
    if not isinstance(fields, dict):
        raise ExpenseReportError("Expense report fields must be an object.")
    if "status" in fields:
        raise ExpenseReportError("A new expense report always starts as a draft; do not pass a status.")
    reports, next_number = _read(store)
    record = make_report(store, fields)
    record["number"] = _number_text(next_number)
    _save(store, reports + [record], next_number + 1)
    return record


def update_report(store, report_id, fields):
    """Replace one draft report's inputs (employee, purpose, date, lines, note). Returns the record."""
    reports, next_number = _read(store)
    current = next((item for item in reports if item["report_id"] == report_id), None)
    if current is None:
        raise ExpenseReportError(f"No saved expense report with id {report_id!r}. Nothing was changed.")
    if current["status"] != "draft":
        raise ExpenseReportError("Only a draft expense report can be edited. Nothing was changed.")
    if not isinstance(fields, dict):
        raise ExpenseReportError("Expense report fields must be an object.")
    editable = ("employee", "purpose", "date", "lines", "note", "payment_account_id")
    merged = {key: current[key] for key in editable}
    for key in editable:
        if key in fields:
            merged[key] = fields[key]
    record = make_report(store, merged, report_id, current["number"])
    _save(store, [record if item["report_id"] == report_id else item for item in reports], next_number)
    return record


def remove_report(store, report_id):
    """Remove one draft report. Returns the remaining reports."""
    reports, next_number = _read(store)
    current = next((item for item in reports if item["report_id"] == report_id), None)
    if current is None:
        raise ExpenseReportError(f"No saved expense report with id {report_id!r}. Nothing was removed.")
    if current["status"] != "draft":
        raise ExpenseReportError("Only a draft expense report can be removed. Nothing was removed.")
    kept = [item for item in reports if item["report_id"] != report_id]
    _save(store, kept, next_number)
    return kept


def _replace(store, reports, next_number, record):
    _save(store, [record if item["report_id"] == record["report_id"] else item for item in reports],
          next_number)
    return record


def _change(store, report_id, action, wanted, on, mutate):
    reports, next_number = _read(store)
    current = next((item for item in reports if item["report_id"] == report_id), None)
    if current is None:
        raise ExpenseReportError(f"No saved expense report with id {report_id!r}. Nothing was changed.")
    if current["status"] != wanted:
        raise ExpenseReportError(
            f"Cannot {action} report {current['number']} because it is {current['status']}, not {wanted}.")
    updated = dict(current)
    mutate(updated, on)
    record = make_report(store, {key: updated[key] for key in FIELDS
                                 if key not in ("report_id", "number")},
                         report_id, current["number"])
    return _replace(store, reports, next_number, record)


def submit_report(store, report_id, on):
    """Draft -> submitted on an ISO date. Returns the updated report."""
    def mutate(record, day):
        record["status"] = "submitted"
        record["submitted_on"] = _iso(day, "Submitted date")
    return _change(store, report_id, "submit", "draft", on, mutate)


def approve_report(store, report_id, on):
    """Submitted -> approved on an ISO date. Returns the updated report."""
    def mutate(record, day):
        record["status"] = "approved"
        record["approved_on"] = _iso(day, "Approved date")
    return _change(store, report_id, "approve", "submitted", on, mutate)


def refuse_report(store, report_id, on):
    """Submitted -> refused on an ISO date. Returns the updated report."""
    def mutate(record, day):
        record["status"] = "refused"
        record["refused_on"] = _iso(day, "Refused date")
    return _change(store, report_id, "refuse", "submitted", on, mutate)


def reimburse_report(store, report_id, on, ref=""):
    """Approved -> reimbursed on an ISO date with an optional reference. No payment is posted."""
    def mutate(record, day):
        record["status"] = "reimbursed"
        record["reimbursement_date"] = _iso(day, "Reimbursement date")
        record["reimbursement_ref"] = _text(ref, "Reimbursement reference", 100)
    return _change(store, report_id, "mark reimbursed", "approved", on, mutate)


def post_reimbursement(store, report_id, *, service, actor=ACTOR, on=None, ref="", payment_account_id=None):
    """Post an approved report's reimbursement and mark it reimbursed. Opt-in; nothing posts without a service.

    One balanced journal on date `on` (default today): debit each line's account for the line amount,
    credit payment_account_id for the total. The command id is deterministic:
    uuid5(NAMESPACE_URL, f"aera-expense-reports:{company_id}:{report_id}").
    A report already posted returns already_posted True and adds nothing. Every refusal saves nothing.
    """
    reports, next_number = _read(store)
    current = next((item for item in reports if item["report_id"] == report_id), None)
    if current is None:
        raise ExpenseReportError(f"No saved expense report with id {report_id!r}. Nothing was posted.")
    if current["posted"]:
        return {"posted": False, "already_posted": True, "command_id": current["command_id"],
                "total": Decimal(current["total"])}
    if current["status"] != "approved":
        raise ExpenseReportError(f"Cannot post reimbursement for report {current['number']} because it is "
                                 f"{current['status']}, not approved. Nothing was posted.")
    if service is None:
        raise ExpenseReportError("No ledger engine is available. Nothing was posted.")
    day = date.today().isoformat() if on in (None, "") else _iso(on, "Reimbursement date")
    paid_account = current["payment_account_id"]
    if payment_account_id not in (None, ""):
        paid_account = _text(payment_account_id, "Payment account", 128)
    if not paid_account:
        raise ExpenseReportError("Set the payment account on this report before posting. Nothing was posted.")
    for index, line in enumerate(current["lines"], start=1):
        if not line.get("account_id"):
            raise ExpenseReportError(f"Line {index} ({line['category']}) needs an expense account before "
                                     "posting. Nothing was posted.")
    metadata = CompanyStore(store.path).read().metadata
    company_id = metadata["company_id"]
    currency = metadata.get("currency", "USD") or "USD"
    command_id = str(uuid5(NAMESPACE_URL, f"aera-expense-reports:{company_id}:{report_id}"))
    candidate = dict(current, status="reimbursed", reimbursement_date=day, reimbursement_ref=_text(ref, "Reimbursement reference", 100),
                     payment_account_id=paid_account, posted=True, command_id=command_id, posted_on=day)
    try:
        record = make_report(store, {key: candidate[key] for key in FIELDS
                                     if key not in ("report_id", "number")},
                             report_id, current["number"])
    except ExpenseReportError as error:
        raise ExpenseReportError(f"{error} Nothing was posted.") from None
    total_text = record["total"]
    splits = [SplitInput(line["account_id"], line["amount"]) for line in record["lines"]]
    splits.append(SplitInput(paid_account, "-" + total_text))
    description = f"Expense report {record['number']}: {record['employee']} - {record['purpose']}"[:300]
    command = PostingCommand(command_id, company_id, day, currency, description, tuple(splits))
    try:
        post_and_record(service, store.path, command, actor=actor)
    except (ValueError, PermissionError) as error:
        raise ExpenseReportError(f"Posting refused: {error}. Nothing was posted.") from None
    _replace(store, reports, next_number, record)
    return {"posted": True, "already_posted": False, "command_id": command_id, "total": Decimal(total_text)}


def reopen_report(store, report_id):
    """Refused -> draft, clearing the submitted and refused dates. Returns the updated report."""
    reports, next_number = _read(store)
    current = next((item for item in reports if item["report_id"] == report_id), None)
    if current is None:
        raise ExpenseReportError(f"No saved expense report with id {report_id!r}. Nothing was changed.")
    if current["status"] != "refused":
        raise ExpenseReportError(
            f"Cannot reopen report {current['number']} because it is {current['status']}, not refused.")
    updated = dict(current)
    updated["status"] = "draft"
    updated["submitted_on"] = ""
    updated["refused_on"] = ""
    record = make_report(store, {key: updated[key] for key in FIELDS
                                 if key not in ("report_id", "number")},
                         report_id, current["number"])
    return _replace(store, reports, next_number, record)


def _year(value):
    if value in (None, ""):
        return None
    text = str(value).strip()
    if isinstance(value, bool) or not text.isdigit() or len(text) != 4 or not 1900 <= int(text) <= 2200:
        raise ExpenseReportError("Year must be a four-digit year, for example 2026.")
    return text


def summary(store, year=None):
    """Rows as saved (optionally for one report year) with totals per status and a grand total."""
    wanted = _year(year)
    reports = list_reports(store)
    if wanted is not None:
        reports = [item for item in reports if item["date"][:4] == wanted]
    rows = [{"report_id": item["report_id"], "number": item["number"], "employee": item["employee"],
             "purpose": item["purpose"], "date": item["date"], "status": item["status"],
             "total": Decimal(item["total"]), "posted": item["posted"]} for item in reports]
    totals = {status: Decimal("0.00") for status in STATUSES}
    for row in rows:
        totals[row["status"]] += row["total"]
    grand = sum(totals.values(), Decimal("0.00"))
    return {"rows": rows, "totals": totals, "grand_total": grand.quantize(CENT), "count": len(rows)}


def reports_csv(rows):
    """CSV text for summary rows: Number, Employee, Date, Purpose, Status, Total."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["Number", "Employee", "Date", "Purpose", "Status", "Total"])
    for row in rows:
        writer.writerow([row["number"], row["employee"], row["date"], row["purpose"], row["status"],
                         f"{Decimal(str(row['total'])):.2f}"])
    return out.getvalue()
