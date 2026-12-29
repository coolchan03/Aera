"""Post inventory movements to the company ledger, once each, with links back to the movement.

The pure calculator in ``aera.inventory`` stays the estimate (FIFO, LIFO, moving weighted average).
This module turns one saved movement at a time into an ordinary balanced posting through
``CompanyService.post``:

  purchase        Dr inventory asset        / Cr accounts payable (or bank)
  adjustment_in   Dr inventory asset        / Cr inventory adjustment account
  sale            Dr receivable (or bank)   / Cr sales income
                  Dr cost of goods sold     / Cr inventory asset
  adjustment_out  Dr inventory adjustment   / Cr inventory asset
                  (a vendor return may debit accounts payable instead)

Cost of sales and the inventory asset use the chosen costing method. Each movement's inventory change
is the change in the item's value rounded to cents, so the posted inventory asset always equals the
costed value after each posted movement (differences of a cent are kept on the movement, never silently
dropped). A movement cannot post until earlier movements of the same item are posted.

A saved link (group ``inventory`` key ``post_links``) records the movement, command and native
transaction. Command IDs are derived from the company and movement ID, so a retry returns the existing
receipt and never posts twice. Links and posted movements are immutable through the normal save path.
"""
from datetime import date
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
import uuid

from aera import inventory, security
from aera.company_records import load_state, update_group
from aera.engine import NativeRuntimeUnavailable
from aera.models import PostingCommand, SplitInput
from aera.money_text import money, parse_money
from aera.postings import read_postings, record_posting
from aera.storage import CompanyStore

GROUP = "inventory"
_NAMESPACE = uuid.UUID("8d4f2b7e-3c1a-4e6f-9b2d-5a7c1e0f9d38")
DEFAULT_METHOD = "fifo"
ACTOR = "aera-desktop-ui"
PENDING = "not posted"
# Invoice and bill lines that name a saved inventory item create these synthetic movements. They are
# derived from the approved document (not saved in the editable movements list) so editing an
# unposted document cannot leave stale stock rows behind. Posting the document posts them with it.
DOC_PREFIX = "DOC:"
RETURN_PREFIX = "RET:"

# role -> human label and the non-placeholder native account types it accepts
ROLE_LABELS = {
    "inventory": "Inventory asset",
    "cogs": "Cost of goods sold",
    "sales": "Sales income",
    "adjustment": "Inventory adjustments",
    "payable": "Accounts payable",
    "receivable": "Accounts receivable",
    "bank": "Bank account",
}
ROLE_TYPES = {
    "inventory": ("ASSET",),
    "cogs": ("EXPENSE",),
    "sales": ("INCOME",),
    "adjustment": ("EXPENSE", "INCOME"),
    "payable": ("PAYABLE",),
    "receivable": ("RECEIVABLE",),
    "bank": ("BANK", "CASH"),
}
ROLE_ORDER = ("inventory", "cogs", "sales", "adjustment", "payable", "receivable", "bank")

# keywords used only as suggestions for the picker; nothing is chosen silently unless it is clear
_ROLE_KEYWORDS = {
    "inventory": ("inventory", "stock"),
    "cogs": ("cost of goods", "cogs"),
    "sales": ("sales",),
    "adjustment": ("inventory adjustment", "adjustment", "shrinkage"),
    "payable": ("accounts payable", "payable"),
    "receivable": ("accounts receivable", "receivable"),
    "bank": ("operating bank", "checking", "bank"),
}
_SINGLE_SUGGEST = frozenset({"payable", "receivable", "bank"})


class InventoryPostingError(ValueError):
    """A refusal the screen shows verbatim. Nothing was posted or saved."""


# ----- saved inventory state -------------------------------------------------
def _store(value):
    return value if isinstance(value, CompanyStore) else CompanyStore(value)


def inventory_state(store):
    """The saved inventory group as a dict (empty when absent)."""
    raw = load_state(_store(store)).get(GROUP)
    return dict(raw) if isinstance(raw, dict) else {}


def read_links(store):
    """movement_id -> saved posting link."""
    rows = inventory_state(store).get("post_links") or []
    return {row["movement_id"]: dict(row) for row in rows
            if isinstance(row, dict) and isinstance(row.get("movement_id"), str)}


def saved_accounts(store):
    raw = inventory_state(store).get("accounts")
    return dict(raw) if isinstance(raw, dict) else {}


def read_method(store):
    method = inventory_state(store).get("method") or DEFAULT_METHOD
    if method not in inventory.METHODS:
        raise InventoryPostingError("Saved costing method is not fifo, lifo or weighted_average.")
    return method


def load_records(store):
    """(items, movements) from the saved inventory group. Raises ValueError naming the bad row."""
    raw = inventory_state(store)
    items = [inventory.item_from_dict(row) for row in raw.get("items") or []]
    movements = [inventory.movement_from_dict(dict(row, unit_cost=row.get("unit_cost") or None))
                 for row in raw.get("movements") or []]
    return items, movements


def is_document_movement(movement_id):
    return isinstance(movement_id, str) and movement_id.startswith(DOC_PREFIX)


def is_return_movement(movement_id):
    return isinstance(movement_id, str) and movement_id.startswith(RETURN_PREFIX)


def is_derived_movement(movement_id):
    return is_document_movement(movement_id) or is_return_movement(movement_id)


def document_movement_id(document_id, line_index):
    return f"{DOC_PREFIX}{document_id}:L{int(line_index):03d}"


def document_id_from_movement(movement_id):
    """The document id inside a DOC: synthetic movement id, or ""."""
    if not is_document_movement(movement_id):
        return ""
    return movement_id[len(DOC_PREFIX):].rsplit(":L", 1)[0]


def return_movement_id(document_id, return_id, line_index):
    return f"{RETURN_PREFIX}{document_id}:{return_id}:L{int(line_index):03d}"


def return_document_id(movement_id):
    """The document id inside a RET: synthetic movement id, or ""."""
    if not is_return_movement(movement_id):
        return ""
    body = movement_id[len(RETURN_PREFIX):]
    return body.rsplit(":L", 1)[0].rsplit(":", 1)[0]


def return_record_id(movement_id):
    """The credit/return id inside a RET: synthetic movement id, or ""."""
    if not is_return_movement(movement_id):
        return ""
    body = movement_id[len(RETURN_PREFIX):]
    parts = body.rsplit(":L", 1)[0].rsplit(":", 1)
    return parts[1] if len(parts) == 2 else ""


def item_document_movement(document_id, line_index):
    """The synthetic movement id for line line_index (1-based) of document_id."""
    return document_movement_id(document_id, line_index)


def linked_lines(doc):
    """Lines of an itemized document that name an inventory item (blank item_id = no stock effect)."""
    details = doc.get("details") or {}
    if not details.get("itemized"):
        return []
    return [line for line in details.get("lines") or []
            if isinstance(line, dict) and str(line.get("item_id") or "").strip()]


def _saved_returns(store):
    """Return records saved with credit notes, in saved order."""
    raw = inventory_state(_store(store)).get("returns") or []
    if not isinstance(raw, list):
        raise InventoryPostingError("Saved inventory returns are damaged. Nothing was posted.")
    return [dict(row) for row in raw if isinstance(row, dict)]


def _return_quantity(raw, label):
    try:
        quantity = parse_money(raw)
    except ValueError:
        raise InventoryPostingError(f"{label} must be an exact decimal quantity. Nothing was posted.") from None
    if quantity <= 0:
        raise InventoryPostingError(f"{label} must be greater than zero. Nothing was posted.")
    try:
        inventory.decimal_text(quantity)
    except ValueError:
        raise InventoryPostingError(f"{label} must be a terminating decimal. Nothing was posted.") from None
    return quantity


def _document_rows(store, *, items=None, documents=None, returns=None, include_returns=True):
    """Synthetic stock movements derived from approved itemized documents and their returns.

    Each row is a dict: document_id, line_index, movement, source (AR/AP), net_amount (Decimal),
    revenue (money text). Return rows add return_id, credit_id, is_return and return_kind
    (customer/vendor). Raises InventoryPostingError on bad or over-returned records.
    """
    store = _store(store)
    if items is None:
        try:
            items, _saved = load_records(store)
        except ValueError as error:
            raise InventoryPostingError(f"Inventory records are not valid: {error}") from None
    known = {item.item_id for item in items}
    if documents is None:
        raw = load_state(store).get("receivables")
        book = raw if hasattr(raw, "to_dict") else None
        if book is None:
            from aera.ar_ap import ReceivablesBook
            book = ReceivablesBook()
        documents = book.to_dict()["documents"]
    from aera import itemized_documents
    out = []
    numbers_by_doc = {}
    docs_by_id = {}
    for doc in documents:
        if not isinstance(doc, dict) or doc.get("kind") not in ("AR", "AP"):
            continue
        details = doc.get("details") or {}
        if not details.get("itemized"):
            continue
        raw_lines = details.get("lines") or []
        if not any(isinstance(line, dict) and str(line.get("item_id") or "").strip() for line in raw_lines):
            continue
        doc_id = str(doc.get("id") or "")
        docs_by_id[doc_id] = doc
        try:
            numbers = itemized_documents._compute({"kind": doc["kind"], "lines": raw_lines,
                                                   "discount": details.get("discount", "0"),
                                                   "tax_rate": details.get("tax_rate", "0")})
        except (ValueError, KeyError, TypeError) as error:
            raise InventoryPostingError(f"{doc_id or 'A document'} cannot be costed: {error} Nothing was posted.") from None
        numbers_by_doc[doc_id] = numbers
        for index, line in enumerate(numbers["lines"], 1):
            item_id = str(raw_lines[index - 1].get("item_id") or "").strip()
            if not item_id:
                continue
            if item_id not in known:
                raise InventoryPostingError(
                    f"{doc_id} line {index} names item {item_id}, which is not in the inventory item list. "
                    "Edit the document and choose a saved item. Nothing was posted.")
            movement_id = document_movement_id(doc_id, index)
            if doc["kind"] == "AR":
                kind, unit_cost, revenue = "sale", None, money(line["net_amount"])
                source = "AR"
            else:
                if line["net_amount"] <= 0:
                    raise InventoryPostingError(
                        f"Bill {doc_id} line {index} has no net cost to add to inventory. Edit the line or "
                        "clear its inventory item. Nothing was posted.")
                unit_cost = Fraction(line["net_amount"]) / Fraction(line["quantity"])
                try:
                    inventory.decimal_text(unit_cost)
                except ValueError:
                    raise InventoryPostingError(
                        f"Bill {doc_id} line {index} cost per unit ({money(line['net_amount'])} / "
                        f"{itemized_documents._qty_text(line['quantity'])}) is not an exact decimal. "
                        "Change the quantity or enter the purchase through Inventory. Nothing was posted.") from None
                kind, revenue, source = "purchase", "0.00", "AP"
            try:
                on = date.fromisoformat(str(doc.get("posted_on") or ""))
            except ValueError:
                raise InventoryPostingError(f"{doc_id} has no valid document date. Nothing was posted.") from None
            word = "Invoice" if doc["kind"] == "AR" else "Bill"
            movement = inventory.Movement(movement_id, item_id, on, kind, line["quantity"], unit_cost,
                                          f"{word} {doc_id} line {index}")
            out.append({"document_id": doc_id, "line_index": index, "movement": movement,
                        "source": source, "net_amount": line["net_amount"], "revenue": revenue})
    if not include_returns:
        return out
    if returns is None:
        returns = _saved_returns(store)
    links = read_links(store)
    returned = {}
    for record in returns:
        if not isinstance(record, dict):
            raise InventoryPostingError("A saved inventory return record is damaged. Nothing was posted.")
        doc_id = str(record.get("document_id") or "")
        doc = docs_by_id.get(doc_id)
        if doc is None:
            continue
        credit_id = str(record.get("credit_id") or record.get("return_id") or "")
        if not credit_id or not any(str(row[0]) == credit_id for row in doc.get("credits") or []):
            continue  # a rolled-back or deleted credit leaves no stock effect
        numbers = numbers_by_doc[doc_id]
        raw_lines = (doc.get("details") or {}).get("lines") or []
        lines = record.get("lines")
        if not isinstance(lines, list):
            raise InventoryPostingError(f"Inventory return {credit_id} is damaged. Nothing was posted.")
        for saved_line in lines:
            if not isinstance(saved_line, dict):
                raise InventoryPostingError(f"Inventory return {credit_id} is damaged. Nothing was posted.")
            try:
                index = int(saved_line.get("line_index"))
            except (TypeError, ValueError):
                raise InventoryPostingError(f"Inventory return {credit_id} has an invalid line. Nothing was posted.") from None
            if not 1 <= index <= len(numbers["lines"]):
                raise InventoryPostingError(f"Inventory return {credit_id} names line {index}, which does not exist. "
                                            "Nothing was posted.")
            item_id = str(raw_lines[index - 1].get("item_id") or "").strip()
            if not item_id:
                raise InventoryPostingError(f"Inventory return {credit_id} names line {index}, which has no "
                                            "inventory item. Nothing was posted.")
            stated_item = str(saved_line.get("item_id") or "").strip()
            if stated_item and stated_item != item_id:
                raise InventoryPostingError(f"Inventory return {credit_id} line {index} names item {stated_item}, "
                                            f"but the document line uses {item_id}. Nothing was posted.")
            quantity = _return_quantity(saved_line.get("quantity"), f"Inventory return {credit_id} line {index}")
            key = (doc_id, index)
            returned[key] = returned.get(key, Fraction(0)) + quantity
            original_quantity = Fraction(numbers["lines"][index - 1]["quantity"])
            if returned[key] > original_quantity:
                raise InventoryPostingError(
                    f"Return {credit_id} takes line {index} of {doc_id} over its quantity "
                    f"{itemized_documents._qty_text(numbers['lines'][index - 1]['quantity'])}. Nothing was posted.")
            try:
                on = date.fromisoformat(str(record.get("posted_on") or ""))
            except ValueError:
                raise InventoryPostingError(f"Inventory return {credit_id} has no valid date. Nothing was posted.") from None
            movement_id = return_movement_id(doc_id, credit_id, index)
            word = "invoice" if doc["kind"] == "AR" else "bill"
            if doc["kind"] == "AR":
                base = links.get(document_movement_id(doc_id, index))
                if base is None or not base.get("native_transaction_id"):
                    raise InventoryPostingError(f"Invoice {doc_id} line {index} is not posted to the ledger, so it "
                                                "cannot be returned. Nothing was posted.")
                try:
                    cogs = Fraction(Decimal(str(base.get("cogs") or "0")))
                except (ArithmeticError, ValueError):
                    cogs = Fraction(0)
                if cogs <= 0:
                    raise InventoryPostingError(f"Invoice {doc_id} line {index} has no cost basis to return. "
                                                "Nothing was posted.")
                unit_cost = cogs / original_quantity
                try:
                    inventory.decimal_text(unit_cost)
                except ValueError:
                    raise InventoryPostingError(
                        f"Invoice {doc_id} line {index} return cost per unit is not an exact decimal. "
                        "Record the return through an Inventory adjustment instead. Nothing was posted.") from None
                movement = inventory.Movement(movement_id, item_id, on, "adjustment_in", quantity, unit_cost,
                                              f"Return on {word} {doc_id} ({credit_id}) line {index}")
            else:
                movement = inventory.Movement(movement_id, item_id, on, "adjustment_out", quantity, None,
                                              f"Return on {word} {doc_id} ({credit_id}) line {index}")
            out.append({"document_id": doc_id, "line_index": index, "movement": movement,
                        "source": doc["kind"], "net_amount": Decimal("0.00"), "revenue": "0.00",
                        "is_return": True, "return_id": credit_id, "credit_id": credit_id,
                        "return_kind": "customer" if doc["kind"] == "AR" else "vendor"})
    return out


def document_rows(store, *, items=None, documents=None):
    """Public wrapper returning the synthetic movement rows of approved itemized documents."""
    return _document_rows(_store(store), items=items, documents=documents)


def active_records(store):
    """(items, movements) including document movements, without voided movements."""
    store = _store(store)
    items, saved = load_records(store)
    links = read_links(store)
    voided = {mid for mid, link in links.items() if link.get("void_native_transaction_id")}
    doc_moves = [row["movement"] for row in _document_rows(store, items=items)]
    return items, [m for m in saved + doc_moves if m.movement_id not in voided]


def ledger_label(link):
    if link is None or not link.get("native_transaction_id"):
        return PENDING
    if link.get("void_native_transaction_id"):
        return f"voided native {link['void_native_transaction_id']}"
    return f"posted native {link['native_transaction_id']}"


def check_records_change(current, new_items, new_movements):
    """Refuse a save that would change posted history or insert before a posted movement.

    current is the saved inventory group (dict); new_items/new_movements are lists of stored dicts.
    Raises ValueError naming the reason; nothing is saved.
    """
    if not isinstance(current, dict):
        return
    links = {row["movement_id"]: row for row in current.get("post_links") or []
             if isinstance(row, dict) and row.get("movement_id") and row.get("native_transaction_id")}
    if not links:
        return

    def norm_item(row):
        try:
            return inventory.item_from_dict(row).as_dict()
        except ValueError:
            return row

    def norm_move(row):
        try:
            return inventory.movement_from_dict(dict(row, unit_cost=row.get("unit_cost") or None)).as_dict()
        except (ValueError, AttributeError):
            return row

    old_items = {row["item_id"]: norm_item(row) for row in current.get("items") or [] if isinstance(row, dict)}
    old_moves = {row["movement_id"]: norm_move(row) for row in current.get("movements") or []
                 if isinstance(row, dict)}
    new_items_by = {row["item_id"]: norm_item(row) for row in new_items}
    new_moves_by = {row["movement_id"]: norm_move(row) for row in new_movements}

    def order_key(row):
        return (row.get("on", ""), 0 if row.get("kind") in inventory.INBOUND else 1,
                row.get("movement_id", ""))

    # Posted document movements are derived from the document, not kept in the movements table.
    # They still lock their item and order, like posted manual movements.
    locked = {}
    for movement_id, link in links.items():
        if movement_id in old_moves:
            locked[movement_id] = old_moves[movement_id]
        elif is_derived_movement(movement_id) and link.get("item_id"):
            locked[movement_id] = {"movement_id": movement_id, "item_id": link["item_id"],
                                   "on": str(link.get("posted_on") or ""), "kind": link.get("kind", "")}
    last_posted = {}
    for movement_id, old in locked.items():
        key = order_key(old)
        item_id = old.get("item_id")
        if item_id not in last_posted or key > last_posted[item_id]:
            last_posted[item_id] = key
    for movement_id, link in links.items():
        old = locked.get(movement_id)
        if old is None:
            continue
        if not is_derived_movement(movement_id):
            if movement_id not in new_moves_by:
                raise ValueError(f"Movement {movement_id} is posted to the ledger and cannot be removed. "
                                 "Nothing was saved.")
            if new_moves_by[movement_id] != old_moves.get(movement_id):
                raise ValueError(f"Movement {movement_id} is posted to the ledger and cannot be changed. "
                                 "Nothing was saved.")
        item_id = old.get("item_id")
        if new_items_by.get(item_id) != old_items.get(item_id):
            raise ValueError(f"Item {item_id} is used by posted movement {movement_id} and cannot be "
                             "changed or removed. Nothing was saved.")
    for movement_id, row in old_moves.items():
        if movement_id in links or movement_id in new_moves_by:
            continue
        item_id = row.get("item_id")
        if item_id in last_posted and order_key(row) <= last_posted[item_id]:
            raise ValueError(f"Movement {movement_id} comes before a posted movement of item {item_id} "
                             "and cannot be removed. Nothing was saved.")
    for movement_id, row in new_moves_by.items():
        if movement_id in links:
            continue
        item_id = row.get("item_id")
        if item_id in last_posted and order_key(row) <= last_posted[item_id]:
            raise ValueError(f"Movement {movement_id} comes on or before a posted movement of item {item_id}. "
                             "Add movements after the last posted movement. Nothing was saved.")
    return None


# ----- account catalog and settings ------------------------------------------
def _account_catalog(service, path):
    """Non-placeholder, active native accounts with names, codes and types; [] when no engine."""
    if service is None:
        return []
    try:
        _snapshot, native = service.inspect(path)
    except NativeRuntimeUnavailable:
        return []
    store = CompanyStore(path)
    state = load_state(store)
    chart = {a["account_id"]: a for a in (state.get("chart") or {}).get("accounts", [])
             if isinstance(a, dict) and isinstance(a.get("account_id"), str)}
    native_details = {}
    details = getattr(native, "details", None)
    if isinstance(details, dict):
        for a in details.get("accounts", []) or []:
            if isinstance(a, dict):
                native_details[a.get("account_id") or a.get("id")] = a
    out = []
    for account in native.book.accounts:
        if account.placeholder or getattr(account, "inactive", False):
            continue
        info = chart.get(account.account_id) or native_details.get(account.account_id) or {}
        out.append({"account_id": account.account_id, "name": str(info.get("name") or account.account_id),
                    "code": str(info.get("code") or ""), "type": account.account_type})
    out.sort(key=lambda a: (a["code"] or "~", a["name"].lower(), a["account_id"]))
    return out


def available_accounts(service, path):
    """Accounts a person may choose for an inventory posting role."""
    return _account_catalog(service, path)


def _pick_account(choices, role):
    if not choices:
        return ""
    keywords = _ROLE_KEYWORDS[role]

    def rank(account):
        name = account["name"].lower()
        hit = next((index for index, word in enumerate(keywords) if word in name), len(keywords))
        return (hit, account["code"] or "~", name, account["account_id"])

    matching = sorted(choices, key=rank)
    if matching and rank(matching[0])[0] < len(keywords):
        return matching[0]["account_id"]
    if len(choices) == 1 and role in _SINGLE_SUGGEST:
        return choices[0]["account_id"]
    return ""


def suggest_accounts(service, path, saved=None):
    """role -> account_id (or '') for prefilling the picker. Saved choices win."""
    catalog = _account_catalog(service, path)
    known = {a["account_id"] for a in catalog}
    saved = saved if isinstance(saved, dict) else saved_accounts(path)
    out = {}
    for role in ROLE_ORDER:
        if saved.get(role) in known:
            out[role] = saved[role]
            continue
        choices = [a for a in catalog if a["type"] in ROLE_TYPES[role]]
        out[role] = _pick_account(choices, role)
    return out


def validate_accounts(service, path, mapping):
    """Check a role -> account mapping against the native chart. Returns the cleaned mapping."""
    if service is None:
        raise InventoryPostingError("Posting inventory needs the GnuCash engine, which is not configured.")
    if not isinstance(mapping, dict):
        raise InventoryPostingError("Inventory account mapping must be a mapping of role to account.")
    catalog = {a["account_id"]: a for a in _account_catalog(service, path)}
    clean = {}
    for role, account_id in mapping.items():
        if role not in ROLE_TYPES:
            raise InventoryPostingError(f"Unknown inventory account role {role!r}.")
        if account_id in (None, ""):
            continue
        label = ROLE_LABELS[role]
        account = catalog.get(account_id)
        if account is None:
            raise InventoryPostingError(f"{label} account is not a non-placeholder active account in this company.")
        if account["type"] not in ROLE_TYPES[role]:
            expected = " or ".join(ROLE_TYPES[role])
            raise InventoryPostingError(f"{label} needs an account of type {expected}, not {account['type']}.")
        clean[role] = account_id
    return clean


def save_accounts(service, path, mapping):
    """Validate and save role -> account IDs in the company file."""
    security.permit(path, "records")
    clean = validate_accounts(service, path, mapping)
    store = CompanyStore(path)

    def mutate(current):
        data = dict(current) if isinstance(current, dict) else {}
        data["accounts"] = clean
        return data, clean

    return update_group(store, GROUP, dict, mutate)


def save_method(path, method):
    """Save the costing method. It cannot change after any movement is posted."""
    security.permit(path, "records")
    if method not in inventory.METHODS:
        raise InventoryPostingError("Costing method must be fifo, lifo or weighted_average.")
    store = CompanyStore(path)
    links = read_links(store)
    used = {link.get("method") for link in links.values() if link.get("method")}
    if used and used != {method}:
        raise InventoryPostingError("The costing method cannot change after movements are posted "
                                    f"({', '.join(sorted(used))}). Nothing was saved.")

    def mutate(current):
        data = dict(current) if isinstance(current, dict) else {}
        data["method"] = method
        return data, method

    return update_group(store, GROUP, dict, mutate)


def _save_link(store, link):
    def mutate(current):
        data = dict(current) if isinstance(current, dict) else {}
        rows = list(data.get("post_links") or [])
        kept = [r for r in rows if not (isinstance(r, dict) and r.get("movement_id") == link["movement_id"])]
        data["post_links"] = kept + [link]
        data["method"] = link["method"]
        return data, link

    return update_group(store, GROUP, dict, mutate)


def _save_links(store, links):
    """Save several posting links in one group write (used when one document posts several lines)."""
    links = list(links)
    if not links:
        return None

    def mutate(current):
        data = dict(current) if isinstance(current, dict) else {}
        rows = list(data.get("post_links") or [])
        incoming = {link["movement_id"]: link for link in links}
        kept = [r for r in rows if not (isinstance(r, dict) and r.get("movement_id") in incoming)]
        data["post_links"] = kept + list(incoming.values())
        data["method"] = links[0]["method"]
        return data, list(incoming.values())

    return update_group(store, GROUP, dict, mutate)


# ----- posting one movement --------------------------------------------------
def command_id_for(company_id, movement_id):
    return str(uuid.uuid5(_NAMESPACE, f"{company_id}:inventory:{movement_id}"))


def _ordered(movements):
    return sorted(movements, key=lambda m: (m.on, 0 if m.inbound else 1, m.movement_id))


def _settlement(movement, settlement):
    """Normalize the settlement choice to the role used opposite inventory."""
    key = (settlement or "").strip().lower()
    if movement.kind == "purchase":
        if key in ("", "credit", "payable"):
            return "payable"
        if key == "bank":
            return "bank"
    elif movement.kind == "sale":
        if key in ("", "credit", "receivable"):
            return "receivable"
        if key == "bank":
            return "bank"
    elif movement.kind == "adjustment_in":
        if key in ("", "adjustment"):
            return "adjustment"
    elif movement.kind == "adjustment_out":
        if key in ("", "adjustment"):
            return "adjustment"
        if key in ("credit", "payable"):
            return "payable"
    raise InventoryPostingError(f"Settlement {settlement!r} is not supported for a {movement.kind} movement. "
                                "Nothing was posted.")


def _sale_price(raw):
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        raise InventoryPostingError("A sale needs a unit price before it can be posted. Nothing was posted.")
    try:
        price = parse_money(raw)
    except ValueError:
        raise InventoryPostingError("Sale price must be an exact decimal number. Nothing was posted.") from None
    if price <= 0:
        raise InventoryPostingError("Sale price must be greater than zero. Nothing was posted.")
    return price


def _roles_for(movement, settlement):
    if movement.kind == "purchase":
        return ("inventory", settlement)
    if movement.kind == "sale":
        return ("inventory", "cogs", "sales", settlement)
    if movement.kind == "adjustment_in":
        return ("inventory", "adjustment")
    return ("inventory", settlement)


def _require_accounts(accounts, roles):
    missing = [ROLE_LABELS[role] for role in roles if not accounts.get(role)]
    if missing:
        raise InventoryPostingError("Choose and save the posting account for: " + ", ".join(missing) +
                                    ". Nothing was posted.")


def _ending(item, movements, method):
    if not movements:
        return Fraction(0)
    return inventory.cost_flow([item], movements, method).items[0].values["ending"]


def _cents_text(value):
    """Two-place text for a Fraction that is already a whole number of cents."""
    return money(inventory.round_cents(value))


def _negative(text):
    return "-" + text


def _description(movement, item):
    words = {"purchase": "purchase", "sale": "sale", "adjustment_in": "adjustment in",
             "adjustment_out": "adjustment out"}[movement.kind]
    text = f"Inventory {words} {movement.movement_id}: {inventory.decimal_text(movement.quantity)} " \
           f"{item.unit} {item.name}"
    return text[:500]


def post_movement(service, path, movement_id, *, unit_price=None, settlement=None, actor=ACTOR):
    """Post one saved inventory movement to the ledger. Returns its saved link.

    A movement that is already posted returns the saved link without another native posting.
    unit_price is required for a sale; settlement is "", "credit", "bank", "adjustment" or "payable"
    (the allowed choices depend on the movement kind). Raises InventoryPostingError on refusal.
    """
    if service is None:
        raise InventoryPostingError("Posting inventory needs the GnuCash engine, which is not configured. "
                                    "Nothing was posted.")
    path = Path(path)
    security.permit(path, "post")
    store = CompanyStore(path)
    try:
        items, saved_movements = load_records(store)
        movements = active_records(store)[1]
    except ValueError as error:
        raise InventoryPostingError(f"Inventory records are not valid: {error}. Nothing was posted.") from None
    if is_document_movement(movement_id):
        doc_id = document_id_from_movement(movement_id)
        raise InventoryPostingError(f"Movement {movement_id} comes from document {doc_id} and is posted with "
                                    "that document. Nothing was posted.")
    if is_return_movement(movement_id):
        doc_id = return_document_id(movement_id)
        raise InventoryPostingError(f"Movement {movement_id} comes from a return on document {doc_id} and is "
                                    "posted with that credit note. Nothing was posted.")
    matches = [m for m in saved_movements if m.movement_id == movement_id]
    if len(matches) != 1:
        raise InventoryPostingError(f"Movement {movement_id!r} is not in the saved inventory list. "
                                    "Nothing was posted.")
    movement = matches[0]
    item = next((i for i in items if i.item_id == movement.item_id), None)
    if item is None:
        raise InventoryPostingError(f"Movement {movement_id} names item {movement.item_id}, which is not in the "
                                    "item list. Nothing was posted.")
    chosen_settlement = _settlement(movement, settlement)
    price = None
    if movement.kind == "sale":
        price = _sale_price(unit_price)
    elif unit_price not in (None, ""):
        raise InventoryPostingError("A sale price applies only to a sale movement. Nothing was posted.")

    links = read_links(store)
    existing = links.get(movement_id)
    if existing is not None and existing.get("void_native_transaction_id"):
        raise InventoryPostingError(f"Movement {movement_id} is voided and cannot be posted again. "
                                    "Nothing was posted.")
    if existing is not None and existing.get("native_transaction_id"):
        if existing.get("settlement") and existing["settlement"] != chosen_settlement and settlement not in (None, ""):
            raise InventoryPostingError(f"Movement {movement_id} is already posted with settlement "
                                        f"{existing['settlement']!r}. Nothing was posted.")
        if movement.kind == "sale" and price is not None and existing.get("unit_price"):
            try:
                recorded = parse_money(existing["unit_price"])
            except ValueError:
                recorded = None
            if recorded is not None and recorded != price:
                raise InventoryPostingError(f"Movement {movement_id} is already posted with sale price "
                                            f"{existing['unit_price']}. Nothing was posted.")
        return existing

    issues = inventory.completeness(items, movements)
    if issues:
        detail = " ".join(issue["message"] for issue in issues[:3])
        raise InventoryPostingError(f"Inventory records are incomplete: {detail} Nothing was posted.")

    ordered_item = [m for m in _ordered(movements) if m.item_id == movement.item_id]
    index = next(i for i, m in enumerate(ordered_item) if m.movement_id == movement_id)
    prior = ordered_item[:index]
    for earlier in prior:
        link = links.get(earlier.movement_id)
        if link is None or not link.get("native_transaction_id"):
            if is_document_movement(earlier.movement_id):
                doc_id = document_id_from_movement(earlier.movement_id)
                raise InventoryPostingError(
                    f"Post {'invoice' if earlier.kind == 'sale' else 'bill'} {doc_id} first. "
                    "Nothing was posted.")
            if is_return_movement(earlier.movement_id):
                raise InventoryPostingError(f"Post the earlier return movement {earlier.movement_id} on "
                                            f"{earlier.on.isoformat()} first. Nothing was posted.")
            raise InventoryPostingError(f"Post the earlier movement {earlier.movement_id} on "
                                        f"{earlier.on.isoformat()} first. Nothing was posted.")
    prefix = ordered_item[:index + 1]
    method = read_method(store)
    ending_before = _ending(item, prior, method)
    ending_after = _ending(item, prefix, method)
    delta = inventory.round_cents(ending_after) - inventory.round_cents(ending_before)
    if movement.inbound and delta <= 0:
        raise InventoryPostingError(f"The costed value added by {movement_id} is zero; there is nothing to post. "
                                    "Nothing was posted.")
    if not movement.inbound and delta >= 0:
        raise InventoryPostingError(f"The costed value removed by {movement_id} rounds to zero; there is nothing "
                                    "to post. Nothing was posted.")
    inventory_change = _cents_text(delta)
    cost = _cents_text(-delta) if not movement.inbound else _cents_text(delta)

    saved = saved_accounts(store)
    roles = _roles_for(movement, chosen_settlement)
    _require_accounts(saved, roles)
    accounts = validate_accounts(service, path, saved)
    _require_accounts(accounts, roles)

    revenue_text = "0.00"
    cogs_text = "0.00"
    if movement.kind == "purchase":
        splits = (SplitInput(accounts["inventory"], inventory_change),
                  SplitInput(accounts[chosen_settlement], _negative(cost)))
        label = "purchase"
    elif movement.kind == "adjustment_in":
        splits = (SplitInput(accounts["inventory"], inventory_change),
                  SplitInput(accounts["adjustment"], _negative(cost)))
        label = "adjustment in"
    elif movement.kind == "sale":
        revenue = inventory.round_cents(movement.quantity * price)
        if revenue <= 0:
            raise InventoryPostingError(f"The price of {movement_id} rounds to zero; nothing was posted.")
        revenue_text = _cents_text(revenue)
        cogs_text = cost
        splits = (SplitInput(accounts[chosen_settlement], revenue_text),
                  SplitInput(accounts["sales"], _negative(revenue_text)),
                  SplitInput(accounts["cogs"], cogs_text),
                  SplitInput(accounts["inventory"], inventory_change))
        label = "sale"
    else:  # adjustment_out
        splits = (SplitInput(accounts[chosen_settlement], cost),
                  SplitInput(accounts["inventory"], inventory_change))
        label = "adjustment out"

    try:
        snapshot, native = service.inspect(path)
    except NativeRuntimeUnavailable:
        raise InventoryPostingError(f"The GnuCash engine is unavailable, so movement {movement_id} was not posted. "
                                    "Nothing was posted.") from None
    company_id = native.book.company_id
    command = PostingCommand(command_id_for(company_id, movement_id), company_id, movement.on.isoformat(),
                             native.book.currency, _description(movement, item), splits, kind="document")
    try:
        receipt = service.post(path, command, expected_generation=snapshot.generation, actor=actor, approved=True)
    except PermissionError:
        raise
    except NativeRuntimeUnavailable:
        raise InventoryPostingError(f"The GnuCash engine is unavailable, so movement {movement_id} was not posted. "
                                    "Nothing was posted.") from None
    except ValueError as error:
        raise InventoryPostingError(f"Posting {movement_id} was refused: {error} Nothing was posted.") from None
    if not getattr(receipt, "native_transaction_id", None):
        raise InventoryPostingError(f"Posting {movement_id} returned no transaction identity; nothing was recorded.")
    record_posting(CompanyStore(path), command, receipt.native_transaction_id)
    link = {"movement_id": movement_id, "item_id": movement.item_id, "kind": movement.kind,
            "posted_on": movement.on.isoformat(), "command_id": command.command_id,
            "native_transaction_id": receipt.native_transaction_id, "method": method,
            "settlement": chosen_settlement,
            "unit_price": inventory.decimal_text(price) if price is not None else "",
            "inventory_change": inventory_change, "cogs": cogs_text, "revenue": revenue_text,
            "accounts": {role: accounts[role] for role in roles}}
    _save_link(CompanyStore(path), link)
    return link


# ----- itemized documents: validation, posting plan, links ----------------------
def _native_inventory_accounts(saved, native_accounts, roles):
    """Check saved inventory role accounts against the native chart. Returns role -> account id."""
    _require_accounts(saved, roles)
    by_id = {getattr(account, "account_id", None): account for account in native_accounts}
    out = {}
    for role in roles:
        account_id = saved.get(role) or ""
        account = by_id.get(account_id)
        label = ROLE_LABELS[role]
        if account is None:
            raise InventoryPostingError(f"{label} account is not a non-placeholder active account in this "
                                        "company. Nothing was posted.")
        if getattr(account, "placeholder", False) or getattr(account, "inactive", False):
            raise InventoryPostingError(f"{label} account must be active and not a group account. "
                                        "Nothing was posted.")
        if getattr(account, "account_type", "") not in ROLE_TYPES[role]:
            expected = " or ".join(ROLE_TYPES[role])
            raise InventoryPostingError(f"{label} needs an account of type {expected}, not "
                                        f"{getattr(account, 'account_type', '')}. Nothing was posted.")
        out[role] = account_id
    return out


def validate_document(store, doc):
    """Check the inventory effect of an itemized document about to be approved or saved.

    Linked lines must name saved items; the combined records (manual movements plus every approved
    itemized document) must still be complete, and a new linked line may not come on or before a
    movement already posted for that item. Raises InventoryPostingError; nothing is written.
    """
    store = _store(store)
    try:
        items, saved = load_records(store)
    except ValueError as error:
        raise InventoryPostingError(f"Inventory records are not valid: {error} Nothing was saved.") from None
    rows = _document_rows(store, items=items, documents=[doc], include_returns=False)
    if not rows:
        return []
    new_moves = [row["movement"] for row in rows]
    new_ids = {movement.movement_id for movement in new_moves}
    links = read_links(store)

    def blocked(movement_id):
        return bool((links.get(movement_id) or {}).get("void_native_transaction_id"))

    active_saved = [m for m in saved if not blocked(m.movement_id)]
    raw = load_state(store).get("receivables")
    book = raw if hasattr(raw, "to_dict") else None
    if book is None:
        from aera.ar_ap import ReceivablesBook
        book = ReceivablesBook()
    others = [other for other in book.to_dict()["documents"] if other.get("id") != doc["id"]]
    other_moves = [row["movement"] for row in _document_rows(store, items=items, documents=others)]
    active = active_saved + other_moves
    moved = {movement.movement_id: movement for movement in active}

    def order_key(movement):
        return (movement.on.isoformat(), 0 if movement.inbound else 1, movement.movement_id)

    for row in rows:
        new = row["movement"]
        key = order_key(new)
        for movement_id, link in links.items():
            if movement_id in new_ids or not link.get("native_transaction_id"):
                continue
            if link.get("item_id") != new.item_id:
                continue
            old = moved.get(movement_id)
            if old is not None:
                old_key = order_key(old)
            else:
                kind = link.get("kind", "")
                old_key = (str(link.get("posted_on") or ""), 0 if kind in inventory.INBOUND else 1, movement_id)
            if old_key >= key:
                if is_document_movement(movement_id):
                    label = (f"{'invoice' if link.get('kind') == 'sale' else 'bill'} "
                             f"{link.get('document_id') or document_id_from_movement(movement_id)}")
                else:
                    label = movement_id
                raise InventoryPostingError(
                    f"{doc['id']} line {row['line_index']} comes on or before posted inventory movement "
                    f"{label} for item {new.item_id}. Enter it after the last posted movement or use an "
                    "Inventory adjustment instead. Nothing was saved.")
    issues = inventory.completeness(items, active + new_moves)
    if issues:
        detail = " ".join(issue["message"] for issue in issues[:3])
        raise InventoryPostingError(f"Inventory records would be incomplete: {detail} Nothing was saved.")
    return new_moves


def prepare_document(path, doc, native_accounts):
    """Validate and plan the inventory and COGS splits for posting one itemized document.

    Returns None when no line names an inventory item. Otherwise returns a dict with
    inventory_account, cogs_account (AR only), extra splits [(account_id, text, memo)] and link
    rows (without command or native transaction ids). Raises InventoryPostingError with
    "Nothing was posted." before any ledger write when anything is refused.
    """
    path = Path(path)
    store = CompanyStore(path)
    try:
        items, saved = load_records(store)
    except ValueError as error:
        raise InventoryPostingError(f"Inventory records are not valid: {error} Nothing was posted.") from None
    rows = _document_rows(store, items=items, documents=[doc], include_returns=False)
    if not rows:
        return None
    links = read_links(store)

    def blocked(movement_id):
        return bool((links.get(movement_id) or {}).get("void_native_transaction_id"))

    raw = load_state(store).get("receivables")
    book = raw if hasattr(raw, "to_dict") else None
    if book is None:
        from aera.ar_ap import ReceivablesBook
        book = ReceivablesBook()
    others = [other for other in book.to_dict()["documents"] if other.get("id") != doc["id"]]
    other_moves = [row["movement"] for row in _document_rows(store, items=items, documents=others)]
    base = [m for m in saved if not blocked(m.movement_id)] + other_moves
    new_moves = [row["movement"] for row in rows]
    new_ids = {movement.movement_id for movement in new_moves}
    combined = base + new_moves
    issues = inventory.completeness(items, combined)
    if issues:
        detail = " ".join(issue["message"] for issue in issues[:3])
        raise InventoryPostingError(f"Inventory records are incomplete: {detail} Nothing was posted.")
    method = read_method(store)
    needed = ["inventory", "cogs"] if doc["kind"] == "AR" else ["inventory"]
    accounts = _native_inventory_accounts(saved_accounts(store), native_accounts, needed)
    ordered = _ordered(combined)
    items_by_id = {item.item_id: item for item in items}
    new_by_id = {row["movement"].movement_id: row for row in rows}
    for movement in new_moves:
        item_moves = [m for m in ordered if m.item_id == movement.item_id]
        index = next(i for i, m in enumerate(item_moves) if m.movement_id == movement.movement_id)
        for earlier in item_moves[:index]:
            if earlier.movement_id in new_ids:
                continue
            link = links.get(earlier.movement_id)
            if link is None or not link.get("native_transaction_id"):
                if is_document_movement(earlier.movement_id):
                    doc_id = document_id_from_movement(earlier.movement_id)
                    raise InventoryPostingError(
                        f"Post {'invoice' if earlier.kind == 'sale' else 'bill'} {doc_id} first. "
                        "Nothing was posted.")
                if is_return_movement(earlier.movement_id):
                    raise InventoryPostingError(f"Post the earlier return movement {earlier.movement_id} on "
                                                f"{earlier.on.isoformat()} first. Nothing was posted.")
                raise InventoryPostingError(f"Post the earlier movement {earlier.movement_id} on "
                                            f"{earlier.on.isoformat()} first. Nothing was posted.")
    link_rows = []
    for row in rows:
        movement = row["movement"]
        item = items_by_id[movement.item_id]
        item_moves = [m for m in ordered if m.item_id == movement.item_id]
        index = next(i for i, m in enumerate(item_moves) if m.movement_id == movement.movement_id)
        before = _ending(item, item_moves[:index], method)
        after = _ending(item, item_moves[:index + 1], method)
        delta = inventory.round_cents(after) - inventory.round_cents(before)
        if movement.inbound and delta <= 0:
            raise InventoryPostingError(f"The costed value added by {movement.movement_id} is zero; there is "
                                        "nothing to post. Nothing was posted.")
        if not movement.inbound and delta >= 0:
            raise InventoryPostingError(f"The costed value removed by {movement.movement_id} rounds to zero; "
                                        "there is nothing to post. Nothing was posted.")
        inventory_change = _cents_text(delta)
        cogs_text = _cents_text(-delta) if not movement.inbound else "0.00"
        if movement.inbound and Decimal(inventory_change) != row["net_amount"]:
            raise InventoryPostingError(
                f"Bill {row['document_id']} line {row['line_index']} inventory cost {inventory_change} does "
                f"not equal the line net amount {money(row['net_amount'])}. Nothing was posted.")
        link = {"movement_id": movement.movement_id, "item_id": movement.item_id, "kind": movement.kind,
                "posted_on": movement.on.isoformat(), "method": method, "settlement": "",
                "unit_price": "", "inventory_change": inventory_change, "cogs": cogs_text,
                "revenue": row["revenue"], "document_id": row["document_id"],
                "line_index": row["line_index"], "accounts": {"inventory": accounts["inventory"]}}
        if not movement.inbound:
            link["accounts"]["cogs"] = accounts["cogs"]
        link_rows.append(link)
    extra_splits = []
    if doc["kind"] == "AR":
        total_cogs = sum((Decimal(link["cogs"]) for link in link_rows), Decimal("0.00"))
        total_inventory = sum((Decimal(link["inventory_change"]) for link in link_rows), Decimal("0.00"))
        if total_cogs != 0 or total_inventory != 0:
            if total_cogs + total_inventory != 0:
                raise InventoryPostingError("The inventory and cost of goods sold amounts do not balance. "
                                            "Nothing was posted.")
            extra_splits.append((accounts["cogs"], f"{total_cogs:.2f}", f"Cost of goods sold on {doc['id']}"))
            extra_splits.append((accounts["inventory"], f"{total_inventory:.2f}", f"Inventory sold on {doc['id']}"))
    return {"inventory_account": accounts["inventory"], "cogs_account": accounts.get("cogs", ""),
            "splits": extra_splits, "links": link_rows}


def publish_document_links(store, plan, *, command_id, native_transaction_id):
    """Save the inventory links for a posted document. Idempotent; called before the AR/AP link is saved."""
    security.permit(Path(getattr(store, "path", store)), "post")
    if not plan or not plan.get("links"):
        return []
    links = []
    for base in plan["links"]:
        link = dict(base)
        link["accounts"] = dict(base.get("accounts") or {})
        link["command_id"] = command_id
        link["native_transaction_id"] = native_transaction_id
        links.append(link)
    _save_links(_store(store), links)
    return links


# ----- returns on itemized documents (credit notes) ---------------------------
def saved_returns(store):
    """Saved credit-note return records."""
    return _saved_returns(store)


def _return_entries(returns):
    """Checked [(line_index, Fraction quantity)] from a caller's return list."""
    if not isinstance(returns, (list, tuple)):
        raise InventoryPostingError("Returned lines must be a list of line_index and quantity. Nothing was posted.")
    out, seen = [], set()
    for entry in returns:
        if not isinstance(entry, dict):
            raise InventoryPostingError("Each returned line must be an object with line_index and quantity. "
                                        "Nothing was posted.")
        unknown = set(entry) - {"line_index", "quantity"}
        if unknown:
            raise InventoryPostingError(f"Returned line has unknown fields: {', '.join(sorted(unknown))}. "
                                        "Nothing was posted.")
        raw_index = entry.get("line_index")
        if isinstance(raw_index, bool):
            raise InventoryPostingError("Returned line_index must be a whole number. Nothing was posted.")
        try:
            index = int(raw_index)
        except (TypeError, ValueError):
            raise InventoryPostingError("Returned line_index must be a whole number. Nothing was posted.") from None
        if index < 1:
            raise InventoryPostingError("Returned line_index starts at 1. Nothing was posted.")
        if index in seen:
            raise InventoryPostingError(f"Line {index} is listed more than once in the return. Nothing was posted.")
        seen.add(index)
        out.append((index, _return_quantity(entry.get("quantity"), f"Returned line {index} quantity")))
    return sorted(out)


def _returned_before(returns, documents_by_id, doc_id):
    """line_index -> Fraction already returned for doc_id by saved, live credit notes."""
    doc = documents_by_id.get(doc_id) or {}
    live = {str(row[0]) for row in doc.get("credits") or []}
    out = {}
    for record in returns:
        if str(record.get("document_id") or "") != doc_id:
            continue
        if str(record.get("return_id") or record.get("credit_id") or "") not in live:
            continue
        for line in record.get("lines") or []:
            try:
                index = int(line.get("line_index"))
                quantity = parse_money(line.get("quantity"))
            except (AttributeError, TypeError, ValueError):
                raise InventoryPostingError("A saved return record is damaged. Nothing was posted.") from None
            out[index] = out.get(index, Fraction(0)) + quantity
    return out


def remaining_return_quantities(store, doc):
    """All remaining returnable quantities on an item-linked document (full-credit helper)."""
    from aera import itemized_documents
    store = _store(store)
    doc_id = str(doc.get("id") or "")
    details = doc.get("details") or {}
    numbers = itemized_documents._compute({"kind": doc["kind"], "lines": details.get("lines") or [],
                                           "discount": details.get("discount", "0"),
                                           "tax_rate": details.get("tax_rate", "0")})
    raw_lines = details.get("lines") or []
    raw = load_state(store).get("receivables")
    all_docs = raw.to_dict()["documents"] if raw is not None and hasattr(raw, "to_dict") else []
    docs_by_id = {d["id"]: d for d in all_docs if isinstance(d, dict) and d.get("id")}
    previous = _returned_before(_saved_returns(store), docs_by_id, doc_id)
    out = []
    for index, line in enumerate(numbers["lines"], 1):
        item_id = str(raw_lines[index - 1].get("item_id") or "").strip()
        if not item_id:
            continue
        remaining = Fraction(line["quantity"]) - previous.get(index, Fraction(0))
        if remaining > 0:
            out.append({"line_index": index, "quantity": inventory.decimal_text(remaining)})
    return out


def _make_return_movement(doc, numbers, line_index, quantity, credit_id, on, links):
    """One synthetic return movement built from the document's saved item line and cost basis."""
    doc_id = str(doc.get("id") or "")
    raw_line = ((doc.get("details") or {}).get("lines") or [])[line_index - 1]
    item_id = str(raw_line.get("item_id") or "").strip()
    movement_id = return_movement_id(doc_id, credit_id, line_index)
    word = "invoice" if doc["kind"] == "AR" else "bill"
    if doc["kind"] == "AR":
        base = links.get(document_movement_id(doc_id, line_index))
        if base is None or not base.get("native_transaction_id"):
            raise InventoryPostingError(f"Invoice {doc_id} line {line_index} is not posted to the ledger, so it "
                                        "cannot be returned. Nothing was posted.")
        try:
            cogs = Fraction(Decimal(str(base.get("cogs") or "0")))
        except (ArithmeticError, ValueError):
            cogs = Fraction(0)
        if cogs <= 0:
            raise InventoryPostingError(f"Invoice {doc_id} line {line_index} has no cost basis to return. "
                                        "Nothing was posted.")
        original_quantity = Fraction(numbers["lines"][line_index - 1]["quantity"])
        unit_cost = cogs / original_quantity
        try:
            inventory.decimal_text(unit_cost)
        except ValueError:
            raise InventoryPostingError(
                f"Invoice {doc_id} line {line_index} return cost per unit is not an exact decimal. "
                "Record the return through an Inventory adjustment instead. Nothing was posted.") from None
        movement = inventory.Movement(movement_id, item_id, on, "adjustment_in", quantity, unit_cost,
                                      f"Return on {word} {doc_id} ({credit_id}) line {line_index}")
    else:
        movement = inventory.Movement(movement_id, item_id, on, "adjustment_out", quantity, None,
                                      f"Return on {word} {doc_id} ({credit_id}) line {line_index}")
    return movement


def _order_key(movement):
    return (movement.on.isoformat(), 0 if movement.inbound else 1, movement.movement_id)


def _link_order_key(link):
    kind = link.get("kind", "")
    return (str(link.get("posted_on") or ""), 0 if kind in inventory.INBOUND else 1,
            str(link.get("movement_id") or ""))


def _label_for_existing(movement_id, link):
    if is_document_movement(movement_id):
        return (f"{'invoice' if (link or {}).get('kind') == 'sale' else 'bill'} "
                f"{(link or {}).get('document_id') or document_id_from_movement(movement_id)}")
    if is_return_movement(movement_id):
        return f"return on document {return_document_id(movement_id)}"
    return movement_id


def prepare_credit_return(path, doc, returns, *, credit_id, credit_amount, posted_on, native_accounts):
    """Plan stock movements and ledger links for a credit note's returned lines.

    returns is the checked caller list [{line_index, quantity}], which may be empty for a price-only credit.
    Returns a plan dict with links, cost_total, account ids and a return record. Nothing is saved here.
    """
    path = Path(path)
    store = CompanyStore(path)
    from aera import itemized_documents
    doc_id = str(doc.get("id") or "")
    if doc.get("kind") not in ("AR", "AP") or not (doc.get("details") or {}).get("itemized"):
        raise InventoryPostingError("Only itemized invoices and bills can have stock returns. Nothing was posted.")
    details = doc.get("details") or {}
    try:
        numbers = itemized_documents._compute({"kind": doc["kind"], "lines": details.get("lines") or [],
                                               "discount": details.get("discount", "0"),
                                               "tax_rate": details.get("tax_rate", "0")})
    except (ValueError, KeyError, TypeError) as error:
        raise InventoryPostingError(f"{doc_id or 'The document'} cannot be costed: {error} Nothing was posted.") from None
    raw_lines = details.get("lines") or []
    entries = _return_entries(returns)
    try:
        on = posted_on if isinstance(posted_on, date) else date.fromisoformat(str(posted_on or "").strip())
    except ValueError:
        raise InventoryPostingError("Credit date must be YYYY-MM-DD. Nothing was posted.") from None
    try:
        items, saved = load_records(store)
    except ValueError as error:
        raise InventoryPostingError(f"Inventory records are not valid: {error} Nothing was posted.") from None
    known = {item.item_id for item in items}
    raw = load_state(store).get("receivables")
    all_docs = raw.to_dict()["documents"] if raw is not None and hasattr(raw, "to_dict") else []
    docs_by_id = {str(d["id"]): d for d in all_docs if isinstance(d, dict) and d.get("id")}
    all_returns = _saved_returns(store)
    # A retry after a crash may already have published this credit's return record; ignore it while planning.
    other_returns = [row for row in all_returns
                     if str(row.get("return_id") or row.get("credit_id") or "") != credit_id]
    previous = _returned_before(other_returns, docs_by_id, doc_id)
    for index, quantity in entries:
        if not 1 <= index <= len(numbers["lines"]):
            raise InventoryPostingError(f"Line {index} does not exist on {doc_id}. Nothing was posted.")
        item_id = str(raw_lines[index - 1].get("item_id") or "").strip()
        if not item_id:
            raise InventoryPostingError(f"Line {index} of {doc_id} is not linked to an inventory item. "
                                        "Nothing was posted.")
        if item_id not in known:
            raise InventoryPostingError(f"Line {index} of {doc_id} names item {item_id}, which is not in the "
                                        "inventory item list. Nothing was posted.")
        original_quantity = Fraction(numbers["lines"][index - 1]["quantity"])
        already = previous.get(index, Fraction(0))
        if already + quantity > original_quantity:
            left = inventory.decimal_text(original_quantity - already) if original_quantity > already else "0"
            raise InventoryPostingError(
                f"Return of {inventory.decimal_text(quantity)} on line {index} of {doc_id} exceeds the "
                f"{inventory.decimal_text(original_quantity)} units on that line; {left} remains returnable. "
                "Nothing was posted.")
        previous[index] = already + quantity
    links = read_links(store)
    base_rows = _document_rows(store, items=items, documents=all_docs, returns=other_returns, include_returns=True)
    voided = {mid for mid, link in links.items() if link.get("void_native_transaction_id")}
    existing = [m for m in saved if m.movement_id not in voided]
    existing += [row["movement"] for row in base_rows if row["movement"].movement_id not in voided]
    proposed = []
    for index, quantity in entries:
        movement = _make_return_movement(doc, numbers, index, quantity, credit_id, on, links)
        proposed.append((index, movement))
    # A return may not jump before a posted movement of the same item: that would change costed postings.
    for _index, movement in proposed:
        key = _order_key(movement)
        item_moves = [m for m in existing if m.item_id == movement.item_id]
        for old in item_moves:
            old_key = _order_key(old)
            link = links.get(old.movement_id)
            if old_key >= key:
                if link is not None and link.get("native_transaction_id") and old.movement_id not in voided:
                    raise InventoryPostingError(
                        f"Return on {doc_id} comes on or before posted inventory movement "
                        f"{_label_for_existing(old.movement_id, link)} for item {movement.item_id}. "
                        "Enter the return after the last posted movement. Nothing was posted.")
            elif link is None or not link.get("native_transaction_id"):
                if is_document_movement(old.movement_id):
                    old_doc = document_id_from_movement(old.movement_id)
                    raise InventoryPostingError(
                        f"Post {'invoice' if old.kind == 'sale' else 'bill'} {old_doc} before returning stock "
                        f"on {doc_id}. Nothing was posted.")
                raise InventoryPostingError(
                    f"Post the earlier movement {old.movement_id} on {old.on.isoformat()} before returning "
                    f"stock on {doc_id}. Nothing was posted.")
    combined = existing + [movement for _index, movement in proposed]
    issues = inventory.completeness(items, combined)
    if issues:
        detail = " ".join(issue["message"] for issue in issues[:3])
        raise InventoryPostingError(f"Inventory records are incomplete: {detail} Nothing was posted.")
    saved_accounts_now = saved_accounts(store)
    needed = ["inventory", "cogs"] if doc["kind"] == "AR" else ["inventory"]
    if doc["kind"] == "AP" and saved_accounts_now.get("adjustment"):
        needed.append("adjustment")
    accounts = _native_inventory_accounts(saved_accounts_now, native_accounts, needed)
    method = read_method(store)
    ordered = _ordered(combined)
    items_by_id = {item.item_id: item for item in items}
    rows = []
    for index, movement in proposed:
        item = items_by_id[movement.item_id]
        item_moves = [m for m in ordered if m.item_id == movement.item_id]
        pos = next(i for i, m in enumerate(item_moves) if m.movement_id == movement.movement_id)
        before = _ending(item, item_moves[:pos], method)
        after = _ending(item, item_moves[:pos + 1], method)
        delta = inventory.round_cents(after) - inventory.round_cents(before)
        if movement.inbound and delta <= 0:
            raise InventoryPostingError(f"The costed value added by return {movement.movement_id} is zero; "
                                        "there is nothing to post. Nothing was posted.")
        if not movement.inbound and delta >= 0:
            raise InventoryPostingError(f"The costed value removed by return {movement.movement_id} is zero; "
                                        "there is nothing to post. Nothing was posted.")
        inventory_change = _cents_text(delta)
        cost_text = _cents_text(delta if movement.inbound else -delta)
        rows.append({"index": index, "movement": movement, "inventory_change": inventory_change,
                     "cost": cost_text, "return_kind": "customer" if doc["kind"] == "AR" else "vendor"})
    link_rows = []
    return_lines = []
    total_cost = Decimal("0.00")
    for row in rows:
        movement = row["movement"]
        cost = Decimal(row["cost"])
        total_cost += cost
        link = {"movement_id": movement.movement_id, "item_id": movement.item_id, "kind": movement.kind,
                "posted_on": movement.on.isoformat(), "method": method, "settlement": "", "unit_price": "",
                "inventory_change": row["inventory_change"],
                "cogs": row["cost"] if doc["kind"] == "AR" else "0.00", "revenue": "0.00",
                "document_id": doc_id, "line_index": row["index"], "credit_id": credit_id,
                "return_id": credit_id, "return_kind": row["return_kind"],
                "accounts": {"inventory": accounts["inventory"]}}
        if doc["kind"] == "AR":
            link["accounts"]["cogs"] = accounts["cogs"]
        link_rows.append(link)
        return_lines.append({"line_index": row["index"], "item_id": movement.item_id,
                             "quantity": inventory.decimal_text(movement.quantity), "cost": row["cost"],
                             "movement_id": movement.movement_id})
    record = None
    if return_lines:
        record = {"return_id": credit_id, "credit_id": credit_id, "document_id": doc_id,
                  "kind": doc["kind"], "posted_on": on.isoformat(), "lines": return_lines,
                  "credit_amount": _cents_text(Decimal(str(credit_amount))), "method": method,
                  "accounts": {role: accounts[role] for role in (["inventory", "cogs"] if doc["kind"] == "AR"
                                                               else ["inventory"])}}
    return {"links": link_rows, "return_record": record, "inventory_account": accounts["inventory"],
            "cogs_account": accounts.get("cogs", ""), "adjustment_account": accounts.get("adjustment", ""),
            "cost_total": f"{total_cost:.2f}"}


def publish_credit_return(store, plan, *, command_id, native_transaction_id):
    """Save a credit note's return record and inventory links in one group write; idempotent."""
    store = _store(store)
    security.permit(store.path, "post")
    if not plan or not plan.get("links"):
        return []
    links = []
    for base in plan["links"]:
        link = dict(base)
        link["accounts"] = dict(base.get("accounts") or {})
        link["command_id"] = command_id
        link["native_transaction_id"] = native_transaction_id
        links.append(link)
    record = dict(plan.get("return_record") or {})
    record["command_id"] = command_id
    record["native_transaction_id"] = native_transaction_id

    def mutate(current):
        data = dict(current) if isinstance(current, dict) else {}
        return_ids = {row.get("return_id") for row in links}
        old_rows = [r for r in data.get("returns") or [] if isinstance(r, dict)
                    and r.get("return_id") not in return_ids]
        if record.get("return_id"):
            old_rows.append(record)
        data["returns"] = old_rows
        post_rows = list(data.get("post_links") or [])
        incoming = {link["movement_id"]: link for link in links}
        data["post_links"] = [r for r in post_rows
                              if not (isinstance(r, dict) and r.get("movement_id") in incoming)] + links
        data["method"] = links[0]["method"]
        return data, links

    return update_group(store, GROUP, dict, mutate)


def void_document_links(store, document_id, *, void_on, reason, command_id, native_transaction_id):
    """Mark every posted base stock movement of a voided document as voided, in one write."""
    store = _store(store)
    security.permit(store.path, "post")
    updated = []

    def mutate(current):
        data = dict(current) if isinstance(current, dict) else {}
        rows = [dict(r) for r in data.get("post_links") or [] if isinstance(r, dict)]
        for row in rows:
            movement_id = row.get("movement_id", "")
            if (is_document_movement(movement_id) and document_id_from_movement(movement_id) == document_id
                    and row.get("native_transaction_id") and not row.get("void_native_transaction_id")):
                row.update({"voided_on": void_on, "void_reason": reason, "void_command_id": command_id,
                            "void_native_transaction_id": native_transaction_id})
                updated.append(dict(row))
        data["post_links"] = rows
        return data, updated

    return update_group(store, GROUP, dict, mutate)


# ----- void one posted manual movement with a reversing ledger entry -----------
def _negated_text(value):
    number = -Decimal(str(value))
    return f"{number.quantize(Decimal('0.01')):.2f}"


def void_movement(service, path, movement_id, *, void_on, reason, actor=ACTOR):
    """Void one posted manual inventory movement with a reversing entry dated void_on.

    Only the latest posted movement of an item may be voided: later costed postings must not be left
    based on a movement that is no longer counted. Document movements are voided with their document
    rules, not here. Returns the updated link. A second void is refused. Nothing is posted on refusal.
    """
    if service is None:
        raise InventoryPostingError("Voiding inventory needs the GnuCash engine, which is not configured. "
                                    "Nothing was posted.")
    path = Path(path)
    security.permit(path, "post")
    store = CompanyStore(path)
    if is_document_movement(movement_id):
        doc_id = document_id_from_movement(movement_id)
        raise InventoryPostingError(
            f"Movement {movement_id} comes from document {doc_id}. Voiding it here would not reverse the "
            "document's receivable, income and tax lines. Nothing was posted.")
    if is_return_movement(movement_id):
        doc_id = return_document_id(movement_id)
        raise InventoryPostingError(
            f"Movement {movement_id} comes from a return on document {doc_id}. Voiding it here would not "
            "reverse the credit note's ledger lines. Nothing was posted.")
    try:
        items, saved_movements = load_records(store)
        active = active_records(store)[1]
    except ValueError as error:
        raise InventoryPostingError(f"Inventory records are not valid: {error} Nothing was posted.") from None
    matches = [m for m in saved_movements if m.movement_id == movement_id]
    if len(matches) != 1:
        raise InventoryPostingError(f"Movement {movement_id!r} is not in the saved inventory list. "
                                    "Nothing was posted.")
    movement = matches[0]
    links = read_links(store)
    link = links.get(movement_id)
    if link is None or not link.get("native_transaction_id"):
        raise InventoryPostingError(f"Movement {movement_id} is not posted to the ledger. Only posted movements "
                                    "can be voided. Nothing was posted.")
    if link.get("void_native_transaction_id"):
        raise InventoryPostingError(f"Movement {movement_id} is already voided. Nothing was posted.")
    reason_text = str(reason or "").strip()
    if not reason_text:
        raise InventoryPostingError("Enter a reason to void a movement. Nothing was posted.")
    if len(reason_text) > 500:
        raise InventoryPostingError("Void reason is longer than 500 characters. Nothing was posted.")
    try:
        on = void_on if isinstance(void_on, date) else date.fromisoformat(str(void_on or "").strip())
    except ValueError:
        raise InventoryPostingError("Void date must be YYYY-MM-DD. Nothing was posted.") from None
    if on < movement.on:
        raise InventoryPostingError("Void date cannot be before the movement date. Nothing was posted.")
    item_moves = [m for m in _ordered(active) if m.item_id == movement.item_id]
    index = next(i for i, m in enumerate(item_moves) if m.movement_id == movement_id)
    later = item_moves[index + 1:]
    if later:
        following = later[0]
        if (links.get(following.movement_id) or {}).get("native_transaction_id"):
            raise InventoryPostingError(
                f"Void the later posted movement {following.movement_id} first (item {movement.item_id}). "
                f"Voiding {movement_id} now would leave later costed postings based on it. Nothing was posted.")
        if is_document_movement(following.movement_id):
            doc_id = document_id_from_movement(following.movement_id)
            raise InventoryPostingError(
                f"A later line of {'invoice' if following.kind == 'sale' else 'bill'} {doc_id} uses item "
                f"{movement.item_id}. Edit or void that unposted document first. Nothing was posted.")
        raise InventoryPostingError(
            f"Movement {following.movement_id} comes after {movement_id} for item {movement.item_id}. Remove "
            f"it first: voiding {movement_id} now would change its cost. Nothing was posted.")
    original = next((posting for posting in read_postings(store)
                     if posting.get("command_id") == link.get("command_id")), None)
    if original is None or not original.get("splits"):
        raise InventoryPostingError(f"The saved posting for {movement_id} is missing, so it cannot be reversed "
                                    "safely. Nothing was posted.")
    try:
        snapshot, native = service.inspect(path)
    except NativeRuntimeUnavailable:
        raise InventoryPostingError(f"The GnuCash engine is unavailable, so {movement_id} was not voided. "
                                    "Nothing was posted.") from None
    company_id = native.book.company_id
    command_id = str(uuid.uuid5(_NAMESPACE, f"{company_id}:inventory:void:{movement_id}"))
    splits = tuple(SplitInput(account, _negated_text(value), "")
                   for account, value in original["splits"] if Decimal(str(value)) != 0)
    if not splits:
        raise InventoryPostingError(f"The saved posting for {movement_id} has no nonzero splits to reverse. "
                                    "Nothing was posted.")
    command = PostingCommand(command_id, company_id, on.isoformat(), native.book.currency,
                             f"Void inventory {movement_id}: {reason_text}"[:500], splits, kind="document")
    try:
        receipt = service.post(path, command, expected_generation=snapshot.generation, actor=actor, approved=True)
    except PermissionError:
        raise
    except NativeRuntimeUnavailable:
        raise InventoryPostingError(f"The GnuCash engine is unavailable, so {movement_id} was not voided. "
                                    "Nothing was posted.") from None
    except ValueError as error:
        raise InventoryPostingError(f"Voiding {movement_id} was refused: {error} Nothing was posted.") from None
    if not getattr(receipt, "native_transaction_id", None):
        raise InventoryPostingError(f"Voiding {movement_id} returned no transaction identity; nothing was recorded.")
    record_posting(CompanyStore(path), command, receipt.native_transaction_id)
    updated = dict(link)
    updated.update({"voided_on": on.isoformat(), "void_reason": reason_text,
                    "void_command_id": command.command_id,
                    "void_native_transaction_id": receipt.native_transaction_id})
    _save_links(CompanyStore(path), [updated])
    return updated


# ----- reading and reconciling posted inventory ------------------------------
def posting_rows(store):
    """Saved links in posting order, ready for a grid."""
    rows = inventory_state(store).get("post_links") or []
    out = []
    for row in rows:
        if not isinstance(row, dict) or not row.get("movement_id"):
            continue
        voided = bool(row.get("void_native_transaction_id"))
        out.append({"movement_id": row["movement_id"], "item_id": row.get("item_id", ""),
                    "kind": row.get("kind", ""), "status": "voided native" if voided else "posted native",
                    "native_transaction_id": row.get("native_transaction_id", ""),
                    "inventory_change": row.get("inventory_change", "0.00"),
                    "cogs": row.get("cogs", "0.00"), "revenue": row.get("revenue", "0.00"),
                    "document_id": row.get("document_id", ""),
                    "voided_on": row.get("voided_on", ""),
                    "void_native_transaction_id": row.get("void_native_transaction_id", ""),
                    "void_reason": row.get("void_reason", "")})
    return out


def item_ledger(store):
    """Movement-level item ledger with running quantity and posting status.

    Includes stock movements derived from itemized documents. Voided movements keep their row but do
    not change quantity on hand. Posted document movements wait for the document to be posted.
    """
    store = _store(store)
    items, saved = load_records(store)
    links = read_links(store)
    voided = {mid for mid, link in links.items() if link.get("void_native_transaction_id")}
    doc_moves = [row["movement"] for row in _document_rows(store, items=items)]
    movements = saved + doc_moves
    issues = inventory.completeness(items, [m for m in movements if m.movement_id not in voided])
    if issues:
        raise InventoryPostingError(" ".join(issue["message"] for issue in issues[:3]))
    names = {item.item_id: item for item in items}
    on_hand = {}
    rows = []
    for movement in _ordered(movements):
        quantity = on_hand.get(movement.item_id, Fraction(0))
        is_void = movement.movement_id in voided
        if not is_void:
            quantity += movement.quantity if movement.inbound else -movement.quantity
            on_hand[movement.item_id] = quantity
        link = links.get(movement.movement_id)
        rows.append({"item_id": movement.item_id, "name": names[movement.item_id].name,
                     "unit": names[movement.item_id].unit, "date": movement.on.isoformat(),
                     "movement_id": movement.movement_id, "kind": movement.kind,
                     "quantity_in": inventory.decimal_text(movement.quantity) if movement.inbound else "",
                     "quantity_out": "" if movement.inbound else inventory.decimal_text(movement.quantity),
                     "on_hand": inventory.decimal_text(quantity),
                     "posted": bool(link and link.get("native_transaction_id")),
                     "voided": is_void, "document_id": (link or {}).get("document_id", ""),
                     "native_transaction_id": (link or {}).get("native_transaction_id", ""),
                     "inventory_change": (link or {}).get("inventory_change", ""),
                     "cogs": (link or {}).get("cogs", ""), "revenue": (link or {}).get("revenue", "")})
    return rows


def _item_posted_value(item, item_moves, links, method, upto):
    """Exact costed ending value of the item through index upto (requires the prefix all posted)."""
    prefix = item_moves[:upto + 1]
    for movement in prefix:
        link = links.get(movement.movement_id)
        if link is None or not link.get("native_transaction_id"):
            raise InventoryPostingError(f"Posted movement {item_moves[upto].movement_id} has an earlier unposted "
                                        "movement. Nothing was reconciled.")
    return _ending(item, prefix, method)


def reconcile(store):
    """Compare the posted ledger accounts with costed posted movements and saved postings."""
    store = _store(store)
    items, movements = active_records(store)
    links = read_links(store)
    method = read_method(store)
    posted_links = [link for link in links.values()
                    if link.get("native_transaction_id") and not link.get("void_native_transaction_id")]
    ordered = _ordered(movements)
    expected_inventory = Decimal("0.00")
    expected_cogs = Decimal("0.00")
    inventory_accounts = set()
    cogs_accounts = set()
    # A voided link still names the accounts that hold its original entry and its reversal.
    for link in links.values():
        if not link.get("native_transaction_id"):
            continue
        used = link.get("accounts") if isinstance(link.get("accounts"), dict) else {}
        if used.get("inventory"):
            inventory_accounts.add(used["inventory"])
        if used.get("cogs"):
            cogs_accounts.add(used["cogs"])
    for item in items:
        item_moves = [m for m in ordered if m.item_id == item.item_id]
        posted_indexes = [i for i, m in enumerate(item_moves)
                          if (links.get(m.movement_id) or {}).get("native_transaction_id")]
        if not posted_indexes:
            continue
        last = max(posted_indexes)
        if any(i not in posted_indexes for i in range(last + 1)):
            raise InventoryPostingError(f"Posted movements for item {item.item_id} have an earlier unposted movement. "
                                        "Nothing was reconciled.")
        after = _item_posted_value(item, item_moves, links, method, last)
        expected_inventory += Decimal(_cents_text(after))
        for index in posted_indexes:
            movement = item_moves[index]
            link = links.get(movement.movement_id) or {}
            # A sale adds cost of goods sold; a customer return takes it back at the returned cost.
            if movement.kind != "sale" and link.get("return_kind") != "customer":
                continue
            before_value = _item_posted_value(item, item_moves, links, method, index - 1) if index else Fraction(0)
            after_value = _item_posted_value(item, item_moves, links, method, index)
            expected_cogs += Decimal(_cents_text(inventory.round_cents(before_value) -
                                                 inventory.round_cents(after_value)))
    ledger_inventory = Decimal("0.00")
    ledger_cogs = Decimal("0.00")
    for posting in read_postings(store):
        for account_id, value in posting.get("splits", []):
            try:
                amount = Decimal(str(value))
            except ArithmeticError:
                continue
            if account_id in inventory_accounts:
                ledger_inventory += amount
            if account_id in cogs_accounts:
                ledger_cogs += amount
    def text(value):
        return f"{value.quantize(Decimal('0.01')):.2f}"
    inventory_difference = ledger_inventory - expected_inventory
    cogs_difference = ledger_cogs - expected_cogs
    return {"method": method, "inventory_accounts": sorted(inventory_accounts),
            "cogs_accounts": sorted(cogs_accounts), "posted_movements": len(posted_links),
            "inventory_ledger": text(ledger_inventory), "inventory_expected": text(expected_inventory),
            "inventory_difference": text(inventory_difference),
            "cogs_ledger": text(ledger_cogs), "cogs_expected": text(expected_cogs),
            "cogs_difference": text(cogs_difference),
            "reconciled": inventory_difference == 0 and cogs_difference == 0}
