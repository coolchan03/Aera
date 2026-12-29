"""Itemized invoices and bills: line validation, totals, drafts and safe edit/void rules.

The saved receivables book (aera.ar_ap) remains the only owner of document balances. An
itemized document carries extra details (lines, discount, tax, terms) inside that book.
Drafts and void records live in the same book but never enter balances, aging or reports.
Native posting is done by aera.arap_posting; nothing here imports Qt or writes a ledger.
"""
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_HALF_UP
from fractions import Fraction
import re
import uuid

from aera import inventory, list_status, security
from aera.ar_ap import BookError, ReceivablesBook
from aera.company_records import load_state, update_group

KINDS = ("AR", "AP")
KIND_LABEL = {"AR": "Invoice", "AP": "Bill"}
PARTY_KIND = {"AR": "customer", "AP": "vendor"}
LINE_ACCOUNT_TYPES = {"AR": ("INCOME",), "AP": ("EXPENSE",)}
TAX_ACCOUNT_TYPES = ("LIABILITY", "ASSET", "EXPENSE")
MAX_LINES = 200
_DOC_NUMBER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,39}$")
_DRAFT_PREFIX = "DRF-"
_CENTS = Decimal("0.01")
_ZERO = Decimal("0.00")
LIFECYCLE_LABELS = {
    "approved": "Approved, pending native",
    "posted": "Posted",
    "partial": "Partly paid",
    "paid": "Paid",
    "pending": "Pending native",
    "void": "Void",
    "draft": "Draft",
}


class ItemizedError(ValueError):
    """A refusal with a readable message. Nothing was saved or posted."""


def _decimal(value, label):
    if isinstance(value, bool):
        raise ItemizedError(f"{label} must be a number.")
    text = str(value if value is not None else "").strip()
    if not text:
        raise ItemizedError(f"{label} is missing.")
    try:
        number = Decimal(text)
    except (InvalidOperation, ValueError):
        raise ItemizedError(f"{label} must be a number.") from None
    if not number.is_finite():
        raise ItemizedError(f"{label} must be a finite number.")
    return number


def _places(number):
    exponent = number.as_tuple().exponent
    return max(0, -exponent)


def money(value, label):
    """An exact amount with at most two decimal places, rounded to cents."""
    number = _decimal(value, label)
    if _places(number) > 2:
        raise ItemizedError(f"{label} has more than two decimal places.")
    return number.quantize(_CENTS)


def _text(value, label, limit, *, required=False):
    text = str(value if value is not None else "").strip()
    if required and not text:
        raise ItemizedError(f"{label} is required.")
    if len(text) > limit:
        raise ItemizedError(f"{label} is longer than {limit} characters.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise ItemizedError(f"{label} must not contain control characters.")
    return text


def _date(value, label, *, required=True):
    text = str(value or "").strip()
    if not text:
        if required:
            raise ItemizedError(f"{label} is missing.")
        return ""
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise ItemizedError(f"{label} must be YYYY-MM-DD.") from None


def _flag(value, label):
    if isinstance(value, bool):
        return value
    if value in (None, 0, "", "0", "false", "False", "no", "off", "No", "Off"):
        return False
    if value in (1, "1", "true", "True", "yes", "on", "Yes", "On"):
        return True
    raise ItemizedError(f"{label} must be true or false.")


def _plain(number):
    """Canonical decimal text without an exponent and without needless trailing zeros."""
    text = format(number.normalize(), "f")
    return "0" if text in ("-0", "") else text


def _qty_text(number):
    return _plain(number)


def _price_text(number):
    text = format(number, "f")
    if "." not in text:
        text += ".00"
    whole, frac = text.split(".")
    frac = frac.rstrip("0")
    if len(frac) < 2:
        frac = (frac + "00")[:2]
    return f"{whole}.{frac}"


def _cents_text(number):
    return f"{number.quantize(_CENTS):.2f}"


def largest_remainder(total, weights):
    """Split total (2-decimal Decimal) over non-negative weights, exact to the cent.

    Each share is rounded down and the leftover cents go to the largest remainders
    (ties in list order). The shares always sum to total exactly.
    """
    total = Decimal(total).quantize(_CENTS)
    values = [Decimal(w) for w in weights]
    if not values:
        return []
    if any(w < 0 for w in values):
        raise ItemizedError("Allocation weights must not be negative.")
    combined = sum(values, Decimal("0"))
    if total == 0 or combined == 0:
        return [_ZERO for _ in values]
    raw = [total * w / combined for w in values]
    floors = [r.quantize(_CENTS, rounding=ROUND_DOWN) for r in raw]
    leftover = int(((total - sum(floors, Decimal("0"))) * 100).to_integral_value())
    order = sorted(range(len(values)), key=lambda i: (-(raw[i] - floors[i]), i))
    out = list(floors)
    for index in order[:leftover]:
        out[index] += _CENTS
    return out


def _normalize_lines(raw_lines):
    if not isinstance(raw_lines, (list, tuple)) or not raw_lines:
        raise ItemizedError("Add at least one line to the invoice or bill.")
    if len(raw_lines) > MAX_LINES:
        raise ItemizedError(f"An invoice or bill may have at most {MAX_LINES} lines.")
    lines = []
    for number, raw in enumerate(raw_lines, 1):
        if not isinstance(raw, dict):
            raise ItemizedError(f"Line {number} is not a valid line.")
        description = _text(raw.get("description"), f"Line {number} description", 300, required=True)
        quantity = _decimal(raw.get("quantity"), f"Line {number} quantity")
        if quantity <= 0:
            raise ItemizedError(f"Line {number} quantity must be greater than zero.")
        if _places(quantity) > 4:
            raise ItemizedError(f"Line {number} quantity has more than four decimal places.")
        unit_price = _decimal(raw.get("unit_price"), f"Line {number} unit price")
        if unit_price < 0:
            raise ItemizedError(f"Line {number} unit price must not be negative.")
        if _places(unit_price) > 4:
            raise ItemizedError(f"Line {number} unit price has more than four decimal places.")
        amount = (quantity * unit_price).quantize(_CENTS, rounding=ROUND_HALF_UP)
        if amount <= 0:
            raise ItemizedError(f"Line {number} amount must be at least 0.01.")
        account_id = _text(raw.get("account_id"), f"Line {number} account", 100, required=True)
        account_name = _text(raw.get("account_name", ""), f"Line {number} account name", 200)
        item_id = _text(raw.get("item_id", ""), f"Line {number} item", 100)
        taxable = _flag(raw.get("taxable", False), f"Line {number} taxable")
        lines.append({"description": description, "quantity": quantity, "unit_price": unit_price,
                      "amount": amount, "account_id": account_id, "account_name": account_name,
                      "item_id": item_id, "taxable": taxable})
    return lines


def _compute(fields):
    """Checked line and document totals, with Decimal values. Raises ItemizedError."""
    kind = fields.get("kind")
    if kind not in KINDS:
        raise ItemizedError("Choose Invoice or Bill.")
    lines = _normalize_lines(fields.get("lines"))
    subtotal = sum((line["amount"] for line in lines), _ZERO)
    discount = money("0" if fields.get("discount") in (None, "") else fields.get("discount"), "Discount")
    if discount < 0:
        raise ItemizedError("Discount must not be negative.")
    if discount > subtotal:
        raise ItemizedError("Discount cannot exceed the subtotal.")
    rate = _decimal("0" if fields.get("tax_rate") in (None, "") else fields.get("tax_rate"), "Tax rate")
    if rate < 0 or rate > 100:
        raise ItemizedError("Tax rate must be between 0 and 100 percent.")
    if _places(rate) > 4:
        raise ItemizedError("Tax rate has more than four decimal places.")
    shares = largest_remainder(discount, [line["amount"] for line in lines]) if discount else [_ZERO] * len(lines)
    taxable_base = _ZERO
    for line, share in zip(lines, shares):
        line["discount_share"] = share
        line["net_amount"] = line["amount"] - share
        if line["taxable"]:
            taxable_base += line["net_amount"]
    tax = (taxable_base * rate / Decimal("100")).quantize(_CENTS, rounding=ROUND_HALF_UP) if rate else _ZERO
    total = subtotal - discount + tax
    if total <= 0:
        raise ItemizedError("The document total must be greater than zero.")
    return {"kind": kind, "lines": lines, "subtotal": subtotal, "discount": discount, "tax_rate": rate,
            "taxable": taxable_base, "tax": tax, "total": total}


def preview(fields):
    """Readable computed totals for the editor. No storage is read or changed."""
    numbers = _compute(fields)
    return {
        "kind": numbers["kind"], "subtotal": _cents_text(numbers["subtotal"]),
        "discount": _cents_text(numbers["discount"]), "tax_rate": _plain(numbers["tax_rate"]),
        "taxable": _cents_text(numbers["taxable"]), "tax": _cents_text(numbers["tax"]),
        "total": _cents_text(numbers["total"]),
        "lines": [{"description": line["description"], "quantity": _qty_text(line["quantity"]),
                   "unit_price": _price_text(line["unit_price"]), "amount": _cents_text(line["amount"]),
                   "discount_share": _cents_text(line["discount_share"]),
                   "net_amount": _cents_text(line["net_amount"]), "account_id": line["account_id"],
                   "account_name": line["account_name"], "item_id": line["item_id"],
                   "taxable": line["taxable"]} for line in numbers["lines"]],
    }


def _state_chart(store):
    state = load_state(store)
    chart = state.get("chart")
    if not chart:
        raise ItemizedError("This company has no saved chart of accounts. Open a company with a chart "
                            "before using itemized documents.")
    return state, chart


def _parties(state):
    return {p["id"]: p for p in state.get("parties", [])}


def _taken_ids(book, exclude_draft=None):
    data = book.to_dict()
    taken = {doc["id"] for doc in data["documents"]}
    taken |= {row["id"] for row in data.get("voided", [])}
    for draft in data.get("drafts", []):
        if draft.get("draft_id") != exclude_draft and draft.get("document_number"):
            taken.add(draft["document_number"])
    return taken


def _next_doc_id(book, kind, exclude_draft=None):
    prefix = "INV" if kind == "AR" else "BILL"
    taken = _taken_ids(book, exclude_draft)
    number = 1 + sum(1 for d in book.to_dict()["documents"] if d["kind"] == kind)
    while True:
        candidate = f"{prefix}-{number:04d}"
        if candidate not in taken:
            return candidate
        number += 1


def _normalized(store, fields, *, book, exclude_draft=None, existing_doc=None):
    """Checked document fields and details. Refuses anything that cannot be saved or posted."""
    state, chart = _state_chart(store)
    kind = fields.get("kind")
    if kind not in KINDS:
        raise ItemizedError("Choose Invoice (AR) or Bill (AP).")
    if existing_doc is not None and existing_doc["kind"] != kind:
        raise ItemizedError("An invoice cannot become a bill, or a bill an invoice.")
    party_id = str(fields.get("party_id") or "").strip()
    if not party_id:
        raise ItemizedError("Choose a customer for the invoice." if kind == "AR" else "Choose a vendor for the bill.")
    party = _parties(state).get(party_id)
    if party is None:
        raise ItemizedError("That customer or vendor does not exist in this company.")
    if party.get("kind") != PARTY_KIND[kind]:
        raise ItemizedError("An invoice needs a customer and a bill needs a vendor.")
    if party_id in list_status.inactive(store, "parties") and (
            existing_doc is None or existing_doc.get("party") != party_id):
        raise ItemizedError("That contact is inactive; make it active first.")
    posted_on = _date(fields.get("posted_on"), "Date")
    due_date = _date(fields.get("due_date"), "Due date", required=False)
    if due_date and due_date < posted_on:
        raise ItemizedError("Due date cannot be before the document date.")
    terms = _text(fields.get("terms", ""), "Terms", 100)
    class_name = _text(fields.get("class_name", ""), "Class", 100)
    project = _text(fields.get("project", ""), "Project", 100)
    location = _text(fields.get("location", ""), "Location", 100)
    memo = _text(fields.get("memo", ""), "Memo", 500)

    numbers = _compute(fields)
    accounts = {a["account_id"]: a for a in chart.get("accounts", [])}
    raw_inventory = state.get("inventory") if isinstance(state.get("inventory"), dict) else {}
    try:
        saved_items = {item.item_id for item in
                       (inventory.item_from_dict(row) for row in raw_inventory.get("items") or [])}
    except ValueError as error:
        raise ItemizedError(f"Saved inventory items are not valid: {error}") from None
    wanted_type = LINE_ACCOUNT_TYPES[kind]
    lines = []
    for index, line in enumerate(numbers["lines"], 1):
        account = accounts.get(line["account_id"])
        if account is None:
            raise ItemizedError(f"Line {index} account is not in this company's chart.")
        if account.get("placeholder") or account.get("account_type") not in wanted_type:
            want = "income" if kind == "AR" else "expense"
            raise ItemizedError(f"Line {index} needs an active, non-group {want} account from the chart.")
        if line["item_id"]:
            if line["item_id"] not in saved_items:
                raise ItemizedError(f"Line {index} item {line['item_id']!r} is not a saved inventory item. "
                                    "Leave it blank or add the item on the Inventory page first.")
            if kind == "AP":
                if line["net_amount"] <= 0:
                    raise ItemizedError(f"Line {index} inventory item has no net cost to add to stock. "
                                        "Edit the line or clear its inventory item.")
                try:
                    inventory.decimal_text(Fraction(line["net_amount"]) / Fraction(line["quantity"]))
                except ValueError:
                    raise ItemizedError(
                        f"Line {index} cost per unit ({_cents_text(line['net_amount'])} / "
                        f"{_qty_text(line['quantity'])}) is not an exact decimal. Change the quantity or "
                        "clear the inventory item and enter the purchase through Inventory.") from None
        lines.append({"description": line["description"], "quantity": _qty_text(line["quantity"]),
                      "unit_price": _price_text(line["unit_price"]), "amount": _cents_text(line["amount"]),
                      "account_id": line["account_id"], "account_name": account.get("name", ""),
                      "item_id": line["item_id"], "taxable": line["taxable"]})
    tax_account = ""
    if numbers["tax"] > 0:
        tax_account = str(fields.get("tax_account") or "").strip()
        if not tax_account:
            raise ItemizedError("Choose a tax account for the tax amount (for example a sales tax payable "
                                "liability account).")
        account = accounts.get(tax_account)
        if account is None:
            raise ItemizedError("The tax account is not in this company's chart.")
        if account.get("placeholder") or account.get("account_type") not in TAX_ACCOUNT_TYPES:
            raise ItemizedError("The tax account must be an active, non-group liability, asset or expense "
                                "account from the chart.")

    number_text = str(fields.get("document_number") or "").strip()
    if existing_doc is not None:
        if number_text and number_text != existing_doc["id"]:
            raise ItemizedError("The document number cannot change after approval.")
        document_number = existing_doc["id"]
    else:
        if number_text and not _DOC_NUMBER.fullmatch(number_text):
            raise ItemizedError("Document number must be 1 to 40 characters: letters, digits, dot, dash, "
                                "slash or underscore, starting with a letter or digit.")
        if number_text and number_text in _taken_ids(book, exclude_draft):
            raise ItemizedError(f"Document number {number_text} is already used in this company.")
        document_number = number_text

    details = {
        "itemized": True, "lines": lines,
        "subtotal": _cents_text(numbers["subtotal"]), "discount": _cents_text(numbers["discount"]),
        "tax_rate": _plain(numbers["tax_rate"]), "tax": _cents_text(numbers["tax"]),
        "total": _cents_text(numbers["total"]), "tax_account": tax_account,
        "terms": terms, "due_date": due_date, "document_number": document_number,
        "class_name": class_name, "project": project, "location": location, "memo": memo,
    }
    normalized = {
        "kind": kind, "party_id": party_id, "document_number": document_number, "posted_on": posted_on,
        "due_date": due_date, "terms": terms, "lines": lines, "discount": _cents_text(numbers["discount"]),
        "tax_rate": _plain(numbers["tax_rate"]), "tax_account": tax_account, "class_name": class_name,
        "project": project, "location": location, "memo": memo,
    }
    return normalized, details, preview({"kind": kind, "lines": lines, "discount": normalized["discount"],
                                         "tax_rate": normalized["tax_rate"]})


def _book(store):
    return load_state(store).get("receivables") or ReceivablesBook()


def list_drafts(store, kind=None):
    """Saved drafts (oldest id first) with computed totals. Drafts are not in balances or reports."""
    rows = []
    for draft in _book(store).drafts():
        if kind is not None and draft.get("kind") != kind:
            continue
        try:
            totals = preview(draft)
        except ItemizedError:
            totals = {"subtotal": "", "tax": "", "total": ""}
        party = _parties(load_state(store)).get(draft.get("party_id"), {})
        rows.append(dict(draft, party_name=party.get("name", ""), subtotal=totals["subtotal"],
                         tax=totals["tax"], total=totals["total"]))
    return rows


def get_draft(store, draft_id):
    for draft in _book(store).drafts():
        if draft["draft_id"] == draft_id:
            return draft
    raise ItemizedError("That draft no longer exists.")


def save_draft(store, fields, draft_id=None):
    """Create or update an itemized draft. Returns the draft id. Nothing enters balances."""
    security.permit(store.path, "records")
    book = _book(store)
    existing = None
    if draft_id:
        existing = get_draft(store, draft_id)
        if existing.get("kind") != fields.get("kind"):
            raise ItemizedError("An invoice draft cannot become a bill draft, or the reverse.")
    normalized, _details, _totals = _normalized(store, fields, book=book, exclude_draft=draft_id)
    new_id = draft_id or _DRAFT_PREFIX + uuid.uuid4().hex[:8]
    draft = dict(normalized, draft_id=new_id)

    def mutate(current):
        current = current if isinstance(current, ReceivablesBook) else ReceivablesBook()
        current.save_draft(new_id, draft)
        return current, new_id

    return update_group(store, "receivables", ReceivablesBook, mutate)


def drop_draft(store, draft_id):
    """Discard one saved draft without touching any approved document."""
    security.permit(store.path, "records")
    def mutate(current):
        current = current if isinstance(current, ReceivablesBook) else ReceivablesBook()
        try:
            current.drop_draft(draft_id)
        except BookError:
            raise ItemizedError("That draft no longer exists.") from None
        return current, draft_id

    return update_group(store, "receivables", ReceivablesBook, mutate)


def editable_reason(store, doc_id):
    """(True, "") when the document may be edited, otherwise (False, readable reason)."""
    from aera import arap_posting
    book = _book(store)
    data = book.to_dict()
    row = next((d for d in data["documents"] if d["id"] == doc_id), None)
    if row is None:
        return False, f"No invoice or bill {doc_id!r} in this company."
    link = arap_posting.read_links(store).get(doc_id)
    if link is not None and link.native_transaction_id:
        return False, (f"{doc_id} is posted to the ledger and cannot be edited. Record a credit note or "
                       "refund instead.")
    if row["payments"] or row["credits"] or row["refunds"]:
        return False, f"{doc_id} has payments, credits or refunds and cannot be edited."
    return True, ""


def is_itemized(store, doc_id):
    row = next((d for d in _book(store).to_dict()["documents"] if d["id"] == doc_id), None)
    return bool(row and (row.get("details") or {}).get("itemized"))


def get_itemized(store, doc_id):
    """Saved document row with itemized details (or None when it is not an itemized document)."""
    row = next((d for d in _book(store).to_dict()["documents"] if d["id"] == doc_id), None)
    if row is None or not (row.get("details") or {}).get("itemized"):
        return None
    return row


def approve_document(store, fields, *, draft_id=None, doc_id=None):
    """Approve a new itemized document (or save edits to one) and return its document id.

    The document enters the receivables book with a zero-activity open balance and is
    pending native posting until arap_posting.post_document succeeds. A draft, when given,
    is removed in the same save.
    """
    security.permit(store.path, "records")
    book = _book(store)
    existing_doc = None
    if doc_id is not None:
        existing_doc = next((d for d in book.to_dict()["documents"] if d["id"] == doc_id), None)
        if existing_doc is None:
            raise ItemizedError(f"No invoice or bill {doc_id!r} in this company.")
        editable, reason = editable_reason(store, doc_id)
        if not editable:
            raise ItemizedError(reason)
        if not (existing_doc.get("details") or {}).get("itemized"):
            raise ItemizedError(f"{doc_id} was recorded as a single amount, not itemized; it cannot be "
                                "edited here.")
    if draft_id:
        draft = get_draft(store, draft_id)
        if doc_id is None and fields.get("kind") and draft.get("kind") != fields.get("kind"):
            raise ItemizedError("An invoice draft cannot become a bill, or the reverse.")
    normalized, details, totals = _normalized(store, fields, book=book, exclude_draft=draft_id,
                                              existing_doc=existing_doc)
    if draft_id is not None:
        draft = get_draft(store, draft_id)
        if existing_doc is not None and draft.get("kind") != existing_doc["kind"]:
            raise ItemizedError("An invoice draft cannot become a bill, or the reverse.")
    target_id = existing_doc["id"] if existing_doc is not None else (
        normalized["document_number"] or _next_doc_id(book, normalized["kind"], exclude_draft=draft_id))
    prospective = dict(normalized, id=target_id, details=dict(details, document_number=target_id))
    from aera import inventory_posting
    if inventory_posting.linked_lines(prospective):
        try:
            inventory_posting.validate_document(store, prospective)
        except inventory_posting.InventoryPostingError as error:
            raise ItemizedError(str(error)) from None

    def mutate(current):
        current = current if isinstance(current, ReceivablesBook) else ReceivablesBook()
        if existing_doc is not None:
            target = existing_doc["id"]
            if target not in {d["id"] for d in current.to_dict()["documents"]}:
                raise ItemizedError(f"{target} no longer exists.")
            if current.has_activity(target):
                raise ItemizedError(f"{target} has payments, credits or refunds and cannot be edited.")
            current.edit_itemized(target, normalized["party_id"], Decimal(totals["total"]),
                                  normalized["posted_on"], details)
        else:
            number = normalized["document_number"] or _next_doc_id(current, normalized["kind"], exclude_draft=draft_id)
            if number in _taken_ids(current, exclude_draft=draft_id):
                raise ItemizedError(f"Document number {number} is already used in this company.")
            details["document_number"] = number
            current.create(normalized["kind"], number, normalized["party_id"], Decimal(totals["total"]),
                           normalized["posted_on"], details)
            target = number
        if draft_id and any(d["draft_id"] == draft_id for d in current.drafts()):
            current.drop_draft(draft_id)
        return current, target

    return update_group(store, "receivables", ReceivablesBook, mutate)


def credit_with_returns(service, path, doc_id, amount, posted_on, returns=None, *, actor="aera-ui"):
    """Record and post a credit note, returning stock for item-linked lines when returns are given.

    `returns` is [{"line_index": 2, "quantity": "1"}] (1-based line numbers, exact decimal quantities).
    An empty list records a price-only credit with no stock movement. When returns is None, the credit
    must close the document; then every remaining item quantity is returned. On any refusal the book
    is restored and nothing is posted or saved.
    """
    from aera import arap_posting, party_book
    security.permit(path, "records")
    security.permit(path, "post")
    if service is None:
        raise ItemizedError("Posting a credit note needs the GnuCash engine, which is not configured. "
                            "Nothing was posted.")
    from aera.storage import CompanyStore
    store = CompanyStore(path)
    state = load_state(store)
    book = state.get("receivables") or ReceivablesBook()
    row = next((d for d in book.to_dict()["documents"] if d["id"] == doc_id), None)
    if row is None:
        raise ItemizedError(f"No invoice or bill {doc_id!r} in this company.")
    if doc_id not in arap_posting.read_links(store):
        raise ItemizedError(f"Post {doc_id} to the ledger before recording a credit note. "
                            "Nothing was changed.")
    book_type, saved = type(book), book.to_dict()
    credit_id = party_book.record_adjustment(store, "credit", doc_id, amount, posted_on)
    company_id = CompanyStore(path).read().metadata["company_id"]
    command_id = arap_posting.command_id_for(company_id, f"credit:{doc_id}/{credit_id}")

    def posted_in_ledger():
        from aera.postings import read_postings
        return any(row.get("command_id") == command_id for row in read_postings(store))

    try:
        arap_posting.post_adjustment(service, path, doc_id, credit_id, "credit", str(amount).strip(),
                                     str(posted_on).strip(), actor=actor, returns=returns)
    except (ValueError, PermissionError) as error:
        if not posted_in_ledger():
            from aera.company_records import update_group
            update_group(store, "receivables", book_type, lambda _c: (book_type.from_dict(saved), None))
            raise ItemizedError(str(error)) from None
        # The ledger posting exists, so keep the credit note and retry once to finish saving
        # the stock links and the AR/AP link instead of rolling back the book.
        try:
            arap_posting.post_adjustment(service, path, doc_id, credit_id, "credit", str(amount).strip(),
                                         str(posted_on).strip(), actor=actor, returns=returns)
        except (ValueError, PermissionError) as second:
            raise ItemizedError(
                f"{error}. Credit note {credit_id} is in the ledger, but its stock return could not be "
                f"saved: {second}") from None
    return credit_id


def void_document(store, doc_id, reason, on="", *, service=None, actor="aera-document-void"):
    """Void an approved document before it is posted, or reverse a posted item-linked document.

    A posted item-linked invoice or bill needs `service` (the ledger engine). Its ledger entry and
    linked stock movements are reversed together and the void record keeps both sides' ids. A posted
    single-amount document or one with payments/credits/refunds is still refused here.
    """
    from aera import arap_posting
    security.permit(store.path, "records")
    reason_text = _text(reason, "Reason", 500, required=True)
    book = _book(store)
    existing_void = next((row for row in book.to_dict().get("voided", [])
                          if row.get("id") == doc_id and row.get("reversal")), None)
    if existing_void is not None:
        if service is None:
            raise ItemizedError(f"{doc_id} is already voided; the ledger engine is not needed for a retry.")
        return existing_void
    row = next((d for d in book.to_dict()["documents"] if d["id"] == doc_id), None)
    if row is None:
        raise ItemizedError(f"No invoice or bill {doc_id!r} in this company.")
    link = arap_posting.read_links(store).get(doc_id)
    if link is not None and link.native_transaction_id:
        from aera import inventory_posting
        if inventory_posting.linked_lines(row):
            voided_on = _date(on, "Void date", required=False) or date.today().isoformat()
            if voided_on < row["posted_on"]:
                raise ItemizedError("Void date cannot be before the document date. Nothing was changed.")
            if service is None:
                raise ItemizedError(f"{doc_id} is posted to the ledger and includes inventory items. Reversing "
                                    "it needs the ledger engine, which is not configured. Nothing was changed.")
            try:
                return arap_posting.reverse_document(service, store.path, doc_id, reason=reason_text,
                                                     on=voided_on, actor=actor)
            except arap_posting.ArapPostingError as error:
                raise ItemizedError(str(error)) from None
        raise ItemizedError(f"{doc_id} is posted to the ledger; it cannot be voided here. Record a credit "
                            "note for the open balance or refund the payment instead. Nothing was changed.")
    voided_on = _date(on, "Void date", required=False) or date.today().isoformat()
    if voided_on < row["posted_on"]:
        raise ItemizedError("Void date cannot be before the document date. Nothing was changed.")

    def mutate(current):
        current = current if isinstance(current, ReceivablesBook) else ReceivablesBook()
        try:
            record = current.void_unposted(doc_id, reason_text, voided_on)
        except BookError as error:
            message = str(error).rstrip(".")
            if message.startswith("has "):
                message = f"{doc_id} {message}"
            else:
                message = message[:1].upper() + message[1:]
            raise ItemizedError(message + ". Nothing was changed.") from None
        return current, record

    return update_group(store, "receivables", ReceivablesBook, mutate)


def voided_rows(store):
    """Void records kept after unposted documents were removed."""
    return _book(store).voided_rows()


def list_extras(store):
    """doc_id -> due date, itemized flag and lifecycle label for the documents table."""
    from aera import arap_posting
    state = load_state(store)
    book = state.get("receivables") or ReceivablesBook()
    links = arap_posting.read_links(store)
    out = {}
    for doc in book.to_dict()["documents"]:
        details = doc.get("details") or {}
        itemized = bool(details.get("itemized"))
        link = links.get(doc["id"])
        balance = book.balance(doc["id"])
        status = book.status(doc["id"])
        if link is not None and link.native_transaction_id:
            lifecycle = "paid" if status == "paid" else "partial" if status == "partial" else "posted"
        else:
            lifecycle = "approved" if itemized else "pending"
        out[doc["id"]] = {"itemized": itemized, "due_date": details.get("due_date", "") if itemized else "",
                          "lifecycle": lifecycle, "lifecycle_label": LIFECYCLE_LABELS[lifecycle],
                          "document_number": details.get("document_number", doc["id"]) if itemized else doc["id"],
                          "balance": f"{balance:.2f}"}
    return out


def preview_saved(store, doc_id):
    """Computed totals for a saved itemized document (None for a single-amount one)."""
    row = get_itemized(store, doc_id)
    if row is None:
        return None
    details = row["details"]
    return preview({"kind": row["kind"], "lines": details.get("lines", []),
                    "discount": details.get("discount", "0"), "tax_rate": details.get("tax_rate", "0")})


def posting_lines(doc, control_account, *, inventory_account=""):
    """[(account_id, signed Decimal, memo)] for an itemized document, in posting order.

    Invoice: AR debit for the total, income credits net of discount, tax credit.
    Bill: expense debits net of discount, tax debit, AP credit for the total. A bill line that
    names an inventory item debits the saved inventory asset account instead of its expense account;
    inventory_account is required for such a line. The control split is set to the exact negative of
    the other splits so the posting always balances; any mismatch with the document total is refused.
    """
    details = doc.get("details") or {}
    if doc.get("kind") not in KINDS or not details.get("itemized") or not details.get("lines"):
        raise ItemizedError("This document has no itemized lines.")
    numbers = _compute({"kind": doc["kind"], "lines": details["lines"],
                        "discount": details.get("discount", "0"), "tax_rate": details.get("tax_rate", "0")})
    receivable = doc["kind"] == "AR"
    by_account = {}
    memos = {}
    order = []
    for line in numbers["lines"]:
        net = line["net_amount"]
        if net == 0:
            continue
        if not receivable and line["item_id"]:
            if not inventory_account:
                raise ItemizedError("Item-linked bill lines need the saved Inventory asset account from "
                                    "Inventory posting settings. Nothing was posted.")
            account = inventory_account
        else:
            account = line["account_id"]
        if account not in by_account:
            by_account[account] = _ZERO
            memos[account] = []
            order.append(account)
        by_account[account] += net
        if line["description"] and line["description"] not in memos[account]:
            memos[account].append(line["description"])
    sign = Decimal("-1") if receivable else Decimal("1")
    lines = [(account, sign * by_account[account], _clip("; ".join(memos[account]))) for account in order]
    if numbers["tax"] > 0:
        tax_account = details.get("tax_account") or ""
        if not tax_account:
            raise ItemizedError("The tax amount needs a tax account. Edit the document and choose one.")
        lines.append((tax_account, sign * numbers["tax"], "Tax" if receivable else "Purchase tax"))
    non_control_total = sum((value for _a, value, _m in lines), _ZERO)
    expected = -numbers["total"] if receivable else numbers["total"]
    if non_control_total != expected:
        raise ItemizedError("The document totals do not add up. Edit the lines and try again.")
    control = (control_account, -non_control_total, "")
    return ([control] + lines) if receivable else (lines + [control])


def validate_posting_accounts(doc, native_accounts):
    """Check line and tax accounts against the native book before publishing. Raises ItemizedError."""
    details = doc.get("details") or {}
    by_id = {account.account_id: account for account in native_accounts}
    receivable = doc.get("kind") == "AR"
    wanted = LINE_ACCOUNT_TYPES["AR" if receivable else "AP"]
    for index, line in enumerate(details.get("lines", []), 1):
        account = by_id.get(line.get("account_id"))
        if account is None:
            raise ItemizedError(f"Line {index} account is not in this company's chart. Nothing was posted.")
        if account.placeholder or account.inactive or account.account_type not in wanted:
            want = "income" if receivable else "expense"
            raise ItemizedError(f"Line {index} needs an active, non-group {want} account in this company's "
                                "chart. Nothing was posted.")
    if Decimal(details.get("tax", "0") or "0") > 0:
        tax_account = details.get("tax_account") or ""
        account = by_id.get(tax_account)
        if account is None:
            raise ItemizedError("The tax account is not in this company's chart. Nothing was posted.")
        if account.placeholder or account.inactive or account.account_type not in TAX_ACCOUNT_TYPES:
            raise ItemizedError("The tax account must be an active, non-group liability, asset or expense "
                                "account. Nothing was posted.")


def _clip(text, limit=2000):
    return text if len(text) <= limit else text[:limit - 3] + "..."


def _state_for_text(store):
    state = load_state(store)
    chart = state.get("chart") or {}
    names = {a["account_id"]: a["name"] for a in chart.get("accounts", [])}
    return state, names


def _document_lines_text(numbers, names):
    rows = ["Description                                 Qty     Unit price       Amount"]
    rows.append("-" * 70)
    for line in numbers["lines"]:
        rows.append(f"{line['description'][:40]:<40} {_qty_text(line['quantity']):>6} "
                    f"{_price_text(line['unit_price']):>13} {_cents_text(line['amount']):>12}")
        extras = []
        account_name = names.get(line["account_id"]) or line.get("account_name") or line["account_id"]
        extras.append(f"Account: {account_name}")
        if line["taxable"]:
            extras.append("Taxable")
        if line["item_id"]:
            extras.append(f"Inventory item: {line['item_id']}")
        if line["discount_share"]:
            extras.append(f"Discount: {_cents_text(line['discount_share'])}")
        if extras:
            rows.append("    " + " | ".join(extras))
    return rows


def _totals_lines(numbers):
    rows = ["-" * 70,
            f"{'Subtotal':<56} {_cents_text(numbers['subtotal']):>12}",
            f"{'Discount':<56} {_cents_text(numbers['discount']):>12}"]
    rate = numbers["tax_rate"]
    if numbers["tax"] or rate:
        rows.append(f"{'Tax (' + _plain(rate) + '% on ' + _cents_text(numbers['taxable']) + ')':<56} "
                    f"{_cents_text(numbers['tax']):>12}")
    else:
        rows.append(f"{'Tax':<56} {_cents_text(numbers['tax']):>12}")
    rows.append(f"{'Total':<56} {_cents_text(numbers['total']):>12}")
    return rows


def _meta_lines(kind, document_number, posted_on, due_date, terms, party_name, class_name, project,
                location, memo):
    label = KIND_LABEL[kind]
    rows = [f"{label.upper()} {document_number}".rstrip(), ""]
    rows.append(f"{'Bill to' if kind == 'AR' else 'Vendor'}: {party_name or '(choose a party)'}")
    period = f"Date: {posted_on or '(missing)'}"
    if due_date:
        period += f"    Due: {due_date}"
    if terms:
        period += f"    Terms: {terms}"
    rows.append(period)
    extras = []
    if class_name:
        extras.append(f"Class: {class_name}")
    if project:
        extras.append(f"Project: {project}")
    if location:
        extras.append(f"Location: {location}")
    if extras:
        rows.append("    ".join(extras))
    if memo:
        rows.append(f"Memo: {memo}")
    rows.append("")
    return rows


def _form_from_details(row):
    details = row.get("details") or {}
    return {"kind": row["kind"], "lines": details.get("lines", []), "discount": details.get("discount", "0"),
            "tax_rate": details.get("tax_rate", "0")}


def document_text(store, doc_id):
    """Printable plain-text preview of one saved invoice or bill."""
    from aera import arap_posting
    state, names = _state_for_text(store)
    extras = list_extras(store)
    info = extras.get(doc_id)
    if info is None:
        raise ItemizedError(f"No invoice or bill {doc_id!r} in this company.")
    book = state.get("receivables") or ReceivablesBook()
    row = next(d for d in book.to_dict()["documents"] if d["id"] == doc_id)
    details = row.get("details") or {}
    party_name = _parties(state).get(row["party"], {}).get("name", row["party"])
    if details.get("itemized"):
        numbers = _compute(_form_from_details(row))
        due, terms = details.get("due_date", ""), details.get("terms", "")
        class_name, project = details.get("class_name", ""), details.get("project", "")
        location, memo = details.get("location", ""), details.get("memo", "")
    else:
        total = Decimal(row["total"])
        numbers = {"kind": row["kind"], "subtotal": total, "discount": _ZERO, "tax_rate": Decimal("0"),
                   "taxable": _ZERO, "tax": _ZERO, "total": total,
                   "lines": [{"description": "Amount", "quantity": Decimal("1"), "unit_price": total,
                              "amount": total, "discount_share": _ZERO, "net_amount": total,
                              "account_id": "", "account_name": "", "item_id": "", "taxable": False}]}
        due = terms = class_name = project = location = memo = ""
    company = ""
    try:
        company = str(store.read().metadata.get("name", "") or "")
    except Exception:
        company = ""
    rows = []
    if company:
        rows += [company, ""]
    rows += _meta_lines(row["kind"], info["document_number"], row["posted_on"], due, terms, party_name,
                        class_name, project, location, memo)
    rows += _document_lines_text(numbers, names)
    rows += _totals_lines(numbers)
    rows.append("")
    ledger = arap_posting.ledger_label(arap_posting.read_links(store).get(doc_id))
    rows.append(f"Status: {info['lifecycle_label']}. Balance: {info['balance']}. Ledger: {ledger}.")
    return "\n".join(rows)


def _saved_ledger_status(store, doc_id, itemized=True, draft=False):
    from aera import arap_posting
    if draft:
        return "DRAFT - not yet approved. Not in balances or the ledger."
    link = arap_posting.read_links(store).get(doc_id)
    if link is not None and link.native_transaction_id:
        return f"Approved and posted to the ledger as transaction {link.native_transaction_id}."
    return "Approved, pending native. Not in the ledger yet."


def form_text(store, fields, *, draft=False, doc_id=None):
    """Printable plain-text preview for editor fields (no save or post). Raises ItemizedError."""
    state, names = _state_for_text(store)
    _state_chart(store)
    numbers = _compute(fields)
    party_id = str(fields.get("party_id") or "").strip()
    party_name = _parties(state).get(party_id, {}).get("name", "")
    if not party_id:
        raise ItemizedError("Choose a customer or vendor first.")
    if not party_name:
        raise ItemizedError("That customer or vendor does not exist in this company.")
    document_number = str(fields.get("document_number") or "").strip() or ("(new)" if not doc_id else doc_id)
    posted_on = _date(fields.get("posted_on"), "Date")
    due_date = _date(fields.get("due_date"), "Due date", required=False)
    if due_date and due_date < posted_on:
        raise ItemizedError("Due date cannot be before the document date.")
    company = ""
    try:
        company = str(store.read().metadata.get("name", "") or "")
    except Exception:
        company = ""
    rows = []
    if company:
        rows += [company, ""]
    rows += _meta_lines(fields["kind"], document_number, posted_on, due_date, str(fields.get("terms", "")).strip(),
                        party_name, str(fields.get("class_name", "")).strip(), str(fields.get("project", "")).strip(),
                        str(fields.get("location", "")).strip(), str(fields.get("memo", "")).strip())
    rows += _document_lines_text(numbers, names)
    rows += _totals_lines(numbers)
    rows.append("")
    if draft:
        rows.append("Status: " + _saved_ledger_status(store, doc_id or "", draft=True))
    elif doc_id:
        rows.append("Status: " + _saved_ledger_status(store, doc_id, itemized=True))
    else:
        rows.append("Status: Preview only. Nothing was saved or posted.")
    return "\n".join(rows)
