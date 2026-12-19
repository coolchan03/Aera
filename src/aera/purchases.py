"""Purchasing records and paid-now expenses: records group "purchases".

Purchase orders never post. Converting one creates a real bill through aera.party_book (numbered
BILL-0001, lines, terms and due date). An open purchase order can be closed and reopened; a closed
order cannot be converted until it is reopened, and a converted order cannot be closed or reopened.
Vendor credits are applied to an AP bill through the saved ReceivablesBook (the same settlement
rules as other documents) or kept unapplied. Paid-now
expenses post one balanced journal through aera.postings.post_and_record (CompanyService.post);
a void posts the exact reversal. Every refusal raises PurchaseError and writes nothing.
"""
from datetime import date
from decimal import Decimal, InvalidOperation
from uuid import NAMESPACE_URL, uuid5

from aera import party_book
from aera.ar_ap import BookError, ReceivablesBook
from aera.company_records import load_state, update_group
from aera.models import PostingCommand, SplitInput
from aera.postings import post_and_record
from aera.records_store import encode_records
from aera.storage import CompanyStore

GROUP = "purchases"
_SECTIONS = ("purchase_orders", "vendor_credits", "expenses")
_PO_KEYS = {"po_id", "number", "vendor_id", "date", "terms", "due_on", "lines", "total", "status", "bill_id"}
_CREDIT_KEYS = {"credit_id", "vendor_id", "date", "amount", "bill_id"}
_EXPENSE_KEYS = {"expense_id", "number", "date", "payee", "memo", "payment_account_id", "lines", "total",
                 "status", "command_id", "native_transaction_id", "void_reason", "reversal_command_id",
                 "voided_on", "vendor_id"}
_EXPENSE_LEGACY_KEYS = _EXPENSE_KEYS - {"vendor_id"}
ENGINE_REFUSAL = ("Posting needs the native GnuCash engine, which is not configured "
                  "(AERA_GNUCASH_PYTHON). Nothing was posted.")


class PurchaseError(ValueError):
    """Refused with a reason. Nothing was written when this is raised."""


def _text(value, label="Value", limit=200):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise PurchaseError(f"{label} must be text")
    text = value.strip()
    if not text or len(text) > limit:
        raise PurchaseError(f"{label} must be 1 to {limit} characters")
    return text


def _optional_text(value, label, limit=300):
    if value is None:
        return ""
    if not isinstance(value, str):
        raise PurchaseError(f"{label} must be text")
    text = value.strip()
    if len(text) > limit:
        raise PurchaseError(f"{label} can be at most {limit} characters")
    return text


def _iso_date(value, label="Date"):
    if not isinstance(value, str):
        raise PurchaseError(f"{label} must be YYYY-MM-DD")
    text = value.strip()
    try:
        date.fromisoformat(text)
    except ValueError:
        raise PurchaseError(f"{label} must be YYYY-MM-DD") from None
    return text


def _money(value, label="Amount"):
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise PurchaseError(f"{label} must be a number")
    try:
        number = Decimal(str(value).strip())
    except InvalidOperation:
        raise PurchaseError(f"{label} must be a number") from None
    if not number.is_finite():
        raise PurchaseError(f"{label} must be finite")
    if number <= 0:
        raise PurchaseError(f"{label} must be greater than zero")
    if number.as_tuple().exponent < -2:
        raise PurchaseError(f"{label} can have at most two decimal places")
    return number


def _empty():
    return {"purchase_orders": [], "vendor_credits": [], "expenses": []}


def _vendors(store):
    return [p for p in party_book.list_parties(store) if p["kind"] == "vendor"]


def _require_vendor(store, vendor_id):
    if not isinstance(vendor_id, str) or not vendor_id.strip():
        raise PurchaseError("Choose a vendor")
    vendor_id = vendor_id.strip()
    if not any(p["id"] == vendor_id for p in _vendors(store)):
        raise PurchaseError("That vendor does not exist in this company")
    return vendor_id


def _next_id(records, key, prefix):
    taken = {item[key] for item in records}
    number = len(records) + 1
    while True:
        candidate = f"{prefix}-{number:04d}"
        if candidate not in taken:
            return candidate
        number += 1


def _valid_po(raw):
    if not isinstance(raw, dict) or set(raw) != _PO_KEYS:
        raise PurchaseError("saved purchase order is damaged")
    if raw["status"] not in ("open", "converted", "closed"):
        raise PurchaseError("saved purchase order has an unknown status")
    if not isinstance(raw["lines"], list) or not raw["lines"]:
        raise PurchaseError("saved purchase order has no lines")
    for line in raw["lines"]:
        if not isinstance(line, list) or len(line) != 2:
            raise PurchaseError("saved purchase order line is damaged")
        _money(line[1], "Line amount")
    _money(raw["total"], "Total")
    _iso_date(raw["date"])
    for key in ("po_id", "number", "vendor_id", "status", "bill_id", "terms", "due_on"):
        if not isinstance(raw[key], str):
            raise PurchaseError("saved purchase order is damaged")
    return raw


def _valid_credit(raw):
    if not isinstance(raw, dict) or set(raw) != _CREDIT_KEYS:
        raise PurchaseError("saved vendor credit is damaged")
    _money(raw["amount"], "Amount")
    _iso_date(raw["date"])
    for key in ("credit_id", "vendor_id", "bill_id"):
        if not isinstance(raw[key], str):
            raise PurchaseError("saved vendor credit is damaged")
    return raw


def _valid_expense(raw):
    if not isinstance(raw, dict) or set(raw) not in (_EXPENSE_KEYS, _EXPENSE_LEGACY_KEYS):
        raise PurchaseError("saved expense is damaged")
    if raw["status"] not in ("posted", "voided"):
        raise PurchaseError("saved expense has an unknown status")
    _money(raw["total"], "Total")
    _iso_date(raw["date"])
    if not isinstance(raw["lines"], list) or not raw["lines"]:
        raise PurchaseError("saved expense has no lines")
    for line in raw["lines"]:
        if not isinstance(line, list) or len(line) != 3:
            raise PurchaseError("saved expense line is damaged")
        _money(line[2], "Line amount")
        if not isinstance(line[0], str) or not isinstance(line[1], str):
            raise PurchaseError("saved expense line is damaged")
    for key in ("expense_id", "number", "payee", "memo", "payment_account_id", "status", "command_id",
                "native_transaction_id", "void_reason", "reversal_command_id", "voided_on"):
        if not isinstance(raw[key], str):
            raise PurchaseError("saved expense is damaged")
    vendor_id = raw.get("vendor_id", "")
    if not isinstance(vendor_id, str) or len(vendor_id) > 128:
        raise PurchaseError("saved expense is damaged")
    normalized = dict(raw)
    normalized["vendor_id"] = vendor_id.strip()
    return normalized


def _data_from_state(state):
    raw = state.get(GROUP)
    if raw is None:
        return _empty()
    if not isinstance(raw, dict) or set(raw) != set(_SECTIONS):
        raise PurchaseError("saved purchases records are damaged")
    out = _empty()
    for key in _SECTIONS:
        if not isinstance(raw[key], list):
            raise PurchaseError("saved purchases records are damaged")
    out["purchase_orders"] = [_valid_po(item) for item in raw["purchase_orders"]]
    out["vendor_credits"] = [_valid_credit(item) for item in raw["vendor_credits"]]
    out["expenses"] = [_valid_expense(item) for item in raw["expenses"]]
    return out


def _load(store):
    return _data_from_state(load_state(store))


def _save(store, data):
    update_group(store, GROUP, _empty, lambda _old: (data, None))


# --- purchase orders -------------------------------------------------------

def create_po(store, fields):
    """Save a nonposting purchase order (PO-0001, ...). Returns the saved record."""
    if not isinstance(fields, dict):
        raise PurchaseError("Purchase order fields are missing")
    vendor_id = _require_vendor(store, fields.get("vendor_id"))
    posted = _iso_date(fields.get("date"))
    raw_lines = fields.get("lines")
    if not isinstance(raw_lines, (list, tuple)) or not raw_lines:
        raise PurchaseError("Add at least one purchase order line")
    if len(raw_lines) > 50:
        raise PurchaseError("A purchase order can have at most 50 lines")
    lines = []
    total = Decimal("0")
    for entry in raw_lines:
        if not isinstance(entry, (list, tuple)) or len(entry) != 2:
            raise PurchaseError("Each purchase order line needs a description and an amount")
        description = _text(entry[0], "Line description")
        amount = _money(entry[1], f"Amount for {description!r}")
        lines.append([description, format(amount, "f")])
        total += amount
    terms_in = _optional_text(fields.get("terms"), "Terms", 100)
    try:
        terms, computed_due = party_book.parse_terms(terms_in, posted)
    except party_book.RecordError as error:
        raise PurchaseError(str(error)) from None
    due = str(fields.get("due_on") or "").strip()
    if due:
        due = _iso_date(due, "Due date")
        if due < posted:
            raise PurchaseError("Due date cannot be before the purchase order date")
    else:
        due = computed_due
    data = _load(store)
    po_id = _next_id(data["purchase_orders"], "po_id", "PO")
    record = {"po_id": po_id, "number": po_id, "vendor_id": vendor_id, "date": posted, "terms": terms,
              "due_on": due, "lines": lines, "total": format(total, "f"), "status": "open", "bill_id": ""}
    data["purchase_orders"].append(record)
    _save(store, data)
    return record


def list_pos(store):
    """Saved purchase orders in saved order."""
    return [dict(item) for item in _load(store)["purchase_orders"]]


def _po(store, po_id):
    data = _load(store)
    record = next((item for item in data["purchase_orders"] if item["po_id"] == po_id), None)
    if record is None:
        raise PurchaseError(f"No purchase order with id {po_id!r}")
    return data, record


def close_po(store, po_id):
    """Close one open purchase order so it cannot be converted to a bill. Returns the saved record."""
    data, record = _po(store, po_id)
    if record["status"] == "converted":
        raise PurchaseError(f"Purchase order {record['number']} is already converted to {record['bill_id']} "
                            "and cannot be closed")
    if record["status"] == "closed":
        raise PurchaseError(f"Purchase order {record['number']} is already closed")
    for item in data["purchase_orders"]:
        if item["po_id"] == po_id:
            item["status"] = "closed"
    _save(store, data)
    return dict(next(item for item in data["purchase_orders"] if item["po_id"] == po_id))


def reopen_po(store, po_id):
    """Reopen one closed purchase order. Returns the saved record."""
    data, record = _po(store, po_id)
    if record["status"] == "converted":
        raise PurchaseError(f"Purchase order {record['number']} is already converted to {record['bill_id']} "
                            "and cannot be reopened")
    if record["status"] == "open":
        raise PurchaseError(f"Purchase order {record['number']} is not closed")
    for item in data["purchase_orders"]:
        if item["po_id"] == po_id:
            item["status"] = "open"
    _save(store, data)
    return dict(next(item for item in data["purchase_orders"] if item["po_id"] == po_id))


def convert_po_to_bill(store, po_id):
    """Create a real bill from one open purchase order once. Returns the bill id. Never posts."""
    data, record = _po(store, po_id)
    if record["status"] == "converted":
        raise PurchaseError(f"Purchase order {record['number']} is already converted to {record['bill_id']}")
    if record["status"] == "closed":
        raise PurchaseError(f"Purchase order {record['number']} is closed. Reopen it before converting to a bill")
    try:
        bill_id = party_book.create_document(
            store, "AP", record["vendor_id"], record["total"], record["date"],
            terms=record["terms"] or None, due_on=record["due_on"] or None,
            lines=[(line[0], line[1]) for line in record["lines"]])
    except party_book.RecordError as error:
        raise PurchaseError(str(error)) from None
    data = _load(store)
    for item in data["purchase_orders"]:
        if item["po_id"] == po_id:
            item["status"] = "converted"
            item["bill_id"] = bill_id
    _save(store, data)
    return bill_id


# --- vendor credits --------------------------------------------------------

def create_vendor_credit(store, fields):
    """Save a vendor credit; apply it to one open bill when bill_id is given. Returns the record."""
    if not isinstance(fields, dict):
        raise PurchaseError("Vendor credit fields are missing")
    vendor_id = _require_vendor(store, fields.get("vendor_id"))
    posted = _iso_date(fields.get("date"))
    amount = _money(fields.get("amount"), "Credit amount")
    bill_id = str(fields.get("bill_id") or "").strip()
    state = load_state(store)
    data = _data_from_state(state)
    credit_id = _next_id(data["vendor_credits"], "credit_id", "VC")
    if bill_id:
        book = state.get("receivables") or ReceivablesBook()
        doc = next((d for d in book.to_dict()["documents"] if d["id"] == bill_id), None)
        if doc is None:
            raise PurchaseError(f"No bill with number {bill_id!r}")
        if doc["kind"] != "AP":
            raise PurchaseError(f"{bill_id} is an invoice, not a bill; a vendor credit applies to a bill")
        if doc["party"] != vendor_id:
            raise PurchaseError(f"Bill {bill_id} belongs to another vendor")
        balance = book.balance(bill_id)
        if amount > balance:
            raise PurchaseError(f"Credit {amount} exceeds the open balance {balance} of bill {bill_id}")
        try:
            book.credit(bill_id, credit_id, amount)
        except BookError as error:
            raise PurchaseError(str(error)) from None
        state["receivables"] = book
    record = {"credit_id": credit_id, "vendor_id": vendor_id, "date": posted,
              "amount": format(amount, "f"), "bill_id": bill_id}
    data["vendor_credits"].append(record)
    state[GROUP] = data
    store.save_records(encode_records(state))
    return record


def list_vendor_credits(store):
    """Saved vendor credits in saved order."""
    return [dict(item) for item in _load(store)["vendor_credits"]]


# --- paid-now expenses (posted through the common boundary) ----------------

def _optional_vendor(store, vendor_id):
    """Blank for no vendor link, or a saved vendor party id. Refusals raise PurchaseError."""
    if vendor_id is None:
        return ""
    if not isinstance(vendor_id, str):
        raise PurchaseError("Vendor must be text")
    text = vendor_id.strip()
    if not text:
        return ""
    if len(text) > 128:
        raise PurchaseError("Vendor id can be at most 128 characters")
    if not any(p["id"] == text for p in _vendors(store)):
        raise PurchaseError("That vendor does not exist in this company")
    return text

def _expense_fields(fields):
    if not isinstance(fields, dict):
        raise PurchaseError("Expense fields are missing")
    posted = _iso_date(fields.get("date"))
    payee = _text(fields.get("payee"), "Payee")
    memo = _optional_text(fields.get("memo"), "Memo", 300)
    payment_account = fields.get("payment_account_id")
    if not isinstance(payment_account, str) or not payment_account.strip():
        raise PurchaseError("Choose the account the expense was paid from")
    payment_account = payment_account.strip()
    raw_lines = fields.get("lines")
    if not isinstance(raw_lines, (list, tuple)) or not raw_lines:
        raise PurchaseError("Add at least one expense line")
    if len(raw_lines) > 50:
        raise PurchaseError("An expense can have at most 50 lines")
    lines = []
    total = Decimal("0")
    for entry in raw_lines:
        if not isinstance(entry, (list, tuple)) or len(entry) != 3:
            raise PurchaseError("Each expense line needs a description, an account and an amount")
        description = _text(entry[0], "Line description")
        account = entry[1]
        if not isinstance(account, str) or not account.strip():
            raise PurchaseError(f"Choose an account for line {description!r}")
        amount = _money(entry[2], f"Amount for {description!r}")
        lines.append([description, account.strip(), format(amount, "f")])
        total += amount
    return posted, payee, memo, payment_account, lines, total


def _command_id(company_id, expense_id):
    return str(uuid5(NAMESPACE_URL, f"aera-expense:{company_id}:{expense_id}"))


def expense_command(metadata, expense_id, posted, payee, memo, payment_account, lines, total):
    """The balanced PostingCommand for one expense: line accounts debited, payment account credited."""
    text = _optional_text(memo, "Memo", 300)
    description = f"Expense {expense_id}: {payee}" + (f" - {text}" if text else "")
    splits = tuple(SplitInput(account, amount) for _desc, account, amount in lines) + \
        (SplitInput(payment_account, "-" + format(total, "f")),)
    return PostingCommand(_command_id(metadata["company_id"], expense_id), metadata["company_id"], posted,
                          metadata.get("currency", "USD"), description, splits)


def create_expense(store, service, fields, *, actor, expense_id=None):
    """Post one paid-now expense through the common boundary and save it. On any refusal nothing is
    saved and nothing is posted. With expense_id of an already saved expense, nothing new is posted."""
    data = _load(store)
    if expense_id is not None:
        existing = next((e for e in data["expenses"] if e["expense_id"] == expense_id), None)
        if existing is not None:
            return existing
    vendor_id = _optional_vendor(store, fields.get("vendor_id") if isinstance(fields, dict) else None)
    posted, payee, memo, payment_account, lines, total = _expense_fields(fields)
    if service is None:
        raise PurchaseError(ENGINE_REFUSAL)
    metadata = CompanyStore(store.path).read().metadata
    chosen_id = _text(expense_id, "Expense number", 64) if expense_id is not None else \
        _next_id(data["expenses"], "expense_id", "EXP")
    command = expense_command(metadata, chosen_id, posted, payee, memo, payment_account, lines, total)
    try:
        receipt = post_and_record(service, store.path, command, actor=actor)
    except (ValueError, PermissionError) as error:
        raise PurchaseError(f"Posting refused: {error}. Nothing was posted.") from None
    record = {"expense_id": chosen_id, "number": chosen_id, "date": posted, "payee": payee, "memo": memo,
              "payment_account_id": payment_account, "lines": lines, "total": format(total, "f"),
              "status": "posted", "command_id": command.command_id, "vendor_id": vendor_id,
              "native_transaction_id": receipt.native_transaction_id or "", "void_reason": "",
              "reversal_command_id": "", "voided_on": ""}
    data = _load(store)
    data["expenses"].append(record)
    _save(store, data)
    return record


def list_expenses(store):
    """Saved expenses in saved order."""
    return [dict(item) for item in _load(store)["expenses"]]


def void_expense(store, service, expense_id, *, actor, reason):
    """Void one posted expense by posting its exact reversal. A second void is refused."""
    text = _optional_text(reason, "Void reason", 500)
    if not text:
        raise PurchaseError("A void needs a reason. Nothing was changed.")
    data = _load(store)
    record = next((item for item in data["expenses"] if item["expense_id"] == expense_id), None)
    if record is None:
        raise PurchaseError(f"No expense with id {expense_id!r}. Nothing was changed.")
    if record["status"] != "posted":
        raise PurchaseError(f"Expense {record['number']} is already voided. Nothing was changed.")
    if service is None:
        raise PurchaseError(ENGINE_REFUSAL.replace("Nothing was posted.", "Nothing was changed."))
    metadata = CompanyStore(store.path).read().metadata
    original = next((p for p in load_state(store).get("postings", [])
                     if p["command_id"] == record["command_id"]), None)
    if original is not None:
        splits = tuple(SplitInput(account, _negate(value)) for account, value in original["splits"])
    else:
        total = Decimal(record["total"])
        splits = tuple(SplitInput(account, "-" + amount) for _desc, account, amount in record["lines"]) + \
            (SplitInput(record["payment_account_id"], format(total, "f")),)
    command = PostingCommand(str(uuid5(NAMESPACE_URL, f"aera-expense-void:{metadata['company_id']}:{expense_id}")),
                             metadata["company_id"], date.today().isoformat(), metadata.get("currency", "USD"),
                             f"Void expense {record['number']}: {text}", splits)
    try:
        receipt = post_and_record(service, store.path, command, actor=actor)
    except (ValueError, PermissionError) as error:
        raise PurchaseError(f"Void refused: {error}. Nothing was changed.") from None
    data = _load(store)
    for item in data["expenses"]:
        if item["expense_id"] == expense_id:
            item["status"] = "voided"
            item["void_reason"] = text
            item["reversal_command_id"] = command.command_id
            item["voided_on"] = command.posted_on
    _save(store, data)
    return next(item for item in data["expenses"] if item["expense_id"] == expense_id)


def _negate(value):
    text = str(value).strip()
    return text[1:] if text.startswith("-") else ("-" + text if text else text)
