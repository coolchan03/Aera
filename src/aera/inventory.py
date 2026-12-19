"""Saved inventory items and stock movements (records group "inventory").

Items are stored in the company file with their movements. Stock value uses weighted average
cost with exact decimals: receive_stock blends the new unit cost into the average cost,
issue_stock keeps the average and computes the cost of goods sold from it, and adjust_stock
records a physical count difference at the average cost. Service items and products whose
stock is not tracked hold no quantity, cost or movements.

Posting to the ledger is optional and opt-in by item. When a movement function is called with a
service (the engine boundary), the item has its posting accounts set and the movement value is not
zero, one balanced journal is posted through aera.postings.post_and_record with a deterministic
command id (company, item and movement position), so a repeated request adds nothing. The rules:
- receive: debit inventory account, credit the payable account when set (the amount owed to the
  vendor; an ordinary journal cannot use a RECEIVABLE/PAYABLE control account, so use a
  LIABILITY account), else the adjustment account when set, else the COGS account;
- issue: debit the COGS account, credit the inventory account;
- adjust up: debit the inventory account, credit the adjustment account when set, else the COGS account;
- adjust down: debit the adjustment account when set, else the COGS account, credit the inventory account.
Without a service the movement is recorded only, as before. A zero-value movement posts nothing.
An identical repeat of the last posted movement is treated as a retry and adds nothing.
"""
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from uuid import NAMESPACE_URL, uuid4, uuid5

from aera.company_records import load_state, update_group
from aera.models import PostingCommand, SplitInput
from aera.postings import post_and_record, read_postings
from aera.storage import CompanyStore

GROUP = "inventory"
KINDS = ("product", "service")
MOVEMENT_TYPES = ("receive", "issue", "adjust")
ACTOR = "aera-inventory"
_POSTING_ACCOUNTS = ("inventory_account_id", "cogs_account_id", "adjustment_account_id", "payable_account_id")
_BASE_ITEM_FIELDS = ("item_id", "sku", "name", "kind", "sale_account_id", "purchase_account_id",
                     "track_stock", "reorder_point", "on_hand", "average_cost", "movements")
_ITEM_FIELDS = _BASE_ITEM_FIELDS + _POSTING_ACCOUNTS
_LEGACY_POSTING_FIELDS = ("inventory_account_id", "cogs_account_id", "adjustment_account_id")
_MOVEMENT_FIELDS = ("date", "type", "quantity", "unit_cost", "reference", "value_change", "memo")
_MOVEMENT_POSTING_FIELDS = ("command_id", "posted")
_MOVEMENT_BILL_FIELDS = ("bill_id",)
_EDITABLE = ("sku", "name", "kind", "sale_account_id", "purchase_account_id", "track_stock",
             "reorder_point") + _POSTING_ACCOUNTS
_CENT = Decimal("0.01")
_AVG = Decimal("0.000001")


class InventoryError(ValueError):
    """Refused with a reason. Nothing was written when this is raised."""


# --- value helpers ---------------------------------------------------------

def _decimal(value, label):
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise InventoryError(f"{label} must be a number. Nothing was saved.")
    try:
        number = Decimal(str(value).strip())
    except InvalidOperation:
        raise InventoryError(f"{label} must be a number. Nothing was saved.") from None
    if not number.is_finite():
        raise InventoryError(f"{label} must be finite. Nothing was saved.")
    return number


def _signed_decimal(value, label, places=6):
    number = _decimal(value, label)
    if number.as_tuple().exponent < -places:
        raise InventoryError(f"{label} can have at most {places} decimal places. Nothing was saved.")
    return number


def _nonneg(value, label, places=6):
    number = _signed_decimal(value, label, places)
    if number < 0:
        raise InventoryError(f"{label} cannot be negative. Nothing was saved.")
    return number


def _qty_text(value):
    number = Decimal(value)
    if number == 0:
        return "0"
    return format(number.normalize(), "f")


def _money_text(value):
    rounded = Decimal(value).quantize(_CENT, rounding=ROUND_HALF_UP)
    if rounded == 0:
        rounded = Decimal("0.00")
    return f"{rounded:.2f}"


def _avg_text(value):
    rounded = Decimal(value).quantize(_AVG, rounding=ROUND_HALF_UP)
    if rounded == 0:
        rounded = Decimal("0.000000")
    return f"{rounded:.6f}"


def _text(value, label, limit, *, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise InventoryError(f"{label} must be text. Nothing was saved.")
    clean = value.strip()
    if required and not clean:
        raise InventoryError(f"{label} is required. Nothing was saved.")
    if len(clean) > limit:
        raise InventoryError(f"{label} must be at most {limit} characters. Nothing was saved.")
    return clean


def _account(value, label):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 128:
        raise InventoryError(f"{label} is required. Nothing was saved.")
    return value.strip()


def _optional_account(value, label):
    if value is None:
        return ""
    if not isinstance(value, str):
        raise InventoryError(f"{label} must be text. Nothing was saved.")
    clean = value.strip()
    if len(clean) > 128:
        raise InventoryError(f"{label} must be at most 128 characters. Nothing was saved.")
    return clean


def _iso_date(value, label):
    if not isinstance(value, str) or not value.strip():
        raise InventoryError(f"{label} must be an ISO date (YYYY-MM-DD). Nothing was saved.")
    try:
        return date.fromisoformat(value.strip()).isoformat()
    except ValueError:
        raise InventoryError(f"{label} must be an ISO date (YYYY-MM-DD). Nothing was saved.") from None


# --- saved records ---------------------------------------------------------

def _base_movement(movement):
    """The recorded movement without its optional posting link."""
    return {key: movement[key] for key in _MOVEMENT_FIELDS}


def _movement(raw):
    keys = set(raw) if isinstance(raw, dict) else set()
    base = set(_MOVEMENT_FIELDS)
    posting = set(_MOVEMENT_POSTING_FIELDS)
    bill = set(_MOVEMENT_BILL_FIELDS)
    if keys not in (base, base | posting, base | bill, base | posting | bill):
        raise InventoryError("saved inventory movement is incomplete")
    kind = raw["type"]
    if kind not in MOVEMENT_TYPES:
        raise InventoryError("saved inventory movement has an unknown type")
    day = _iso_date(raw["date"], "Movement date")
    qty = _signed_decimal(raw["quantity"], "Movement quantity")
    if kind == "receive" and qty <= 0:
        raise InventoryError("saved received movement must have a positive quantity")
    if kind == "issue" and qty >= 0:
        raise InventoryError("saved issued movement must have a negative quantity")
    if kind == "adjust" and qty == 0:
        raise InventoryError("saved adjusted movement must have a non-zero quantity")
    unit = raw["unit_cost"]
    unit_text = "" if unit == "" else _avg_text(_nonneg(unit, "Movement unit cost"))
    change = _signed_decimal(raw["value_change"], "Movement value change", places=2)
    out = {"date": day, "type": kind, "quantity": _qty_text(qty), "unit_cost": unit_text,
           "reference": _text(raw["reference"], "Movement reference", 200),
           "value_change": _money_text(change), "memo": _text(raw["memo"], "Movement memo", 200)}
    if "command_id" in raw:
        if raw["posted"] is not True:
            raise InventoryError("saved inventory movement has a damaged posting flag")
        command = raw["command_id"]
        if not isinstance(command, str) or not command.strip() or len(command.strip()) > 128:
            raise InventoryError("saved inventory movement has a damaged posting command")
        out["command_id"] = command.strip()
        out["posted"] = True
    if "bill_id" in raw:
        if kind != "receive":
            raise InventoryError("Only a received movement can link to a bill. Nothing was saved.")
        bill_id = raw["bill_id"]
        if not isinstance(bill_id, str) or not bill_id.strip() or len(bill_id.strip()) > 128:
            raise InventoryError("saved inventory movement has a damaged bill link")
        out["bill_id"] = bill_id.strip()
    return out


def _item(raw):
    """Validate a saved item record (or a record ready to save) and return a normalized copy.
    Records saved before posting accounts existed (no posting account keys) still load."""
    keys = set(raw) if isinstance(raw, dict) else set()
    if keys not in (set(_ITEM_FIELDS), set(_BASE_ITEM_FIELDS),
                    set(_BASE_ITEM_FIELDS + _LEGACY_POSTING_FIELDS)):
        raise InventoryError("saved inventory item is incomplete")
    item_id = _account(raw["item_id"], "Item id")
    sku = _text(raw["sku"], "SKU", 40)
    name = _text(raw["name"], "Item name", 200, required=True)
    kind = raw["kind"]
    if kind not in KINDS:
        raise InventoryError("item kind must be product or service. Nothing was saved.")
    sale = _account(raw["sale_account_id"], "Sale account")
    purchase = _text(raw["purchase_account_id"], "Purchase account", 128)
    if kind == "product" and not purchase:
        raise InventoryError("a product item needs a purchase account. Nothing was saved.")
    track = raw["track_stock"]
    if type(track) is not bool:
        raise InventoryError("track_stock must be true or false. Nothing was saved.")
    if track and kind != "product":
        raise InventoryError("only product items can track stock. Nothing was saved.")
    reorder = _nonneg(raw["reorder_point"], "Reorder point")
    on_hand = _nonneg(raw["on_hand"], "Quantity on hand")
    avg = _nonneg(raw["average_cost"], "Average cost")
    raw_moves = raw["movements"]
    if not isinstance(raw_moves, (list, tuple)):
        raise InventoryError("saved inventory movements must be a list")
    moves = tuple(_movement(m) for m in raw_moves)
    running = Decimal("0")
    for move in moves:
        running += Decimal(move["quantity"])
        if running < 0:
            raise InventoryError("saved inventory movements take stock below zero")
    if not track:
        if on_hand != 0 or avg != 0 or moves:
            raise InventoryError("an item that does not track stock cannot hold quantity, cost or movements")
    elif running != on_hand:
        raise InventoryError("saved inventory quantity on hand does not match its movements")
    accounts = {key: _optional_account(raw.get(key, ""), key.replace("_", " ").capitalize())
                for key in _POSTING_ACCOUNTS}
    return {"item_id": item_id, "sku": sku, "name": name, "kind": kind, "sale_account_id": sale,
            "purchase_account_id": purchase, "track_stock": track, "reorder_point": _qty_text(reorder),
            "on_hand": _qty_text(on_hand), "average_cost": _avg_text(avg), "movements": moves,
            "inventory_account_id": accounts["inventory_account_id"],
            "cogs_account_id": accounts["cogs_account_id"],
            "adjustment_account_id": accounts["adjustment_account_id"],
            "payable_account_id": accounts["payable_account_id"]}


def _validated(items):
    if not isinstance(items, list):
        raise InventoryError("saved inventory group has an unexpected shape")
    out = []
    seen_ids = set()
    seen_skus = set()
    for raw in items:
        record = _item(raw)
        if record["item_id"] in seen_ids:
            raise InventoryError(f"item id {record['item_id']!r} is saved twice")
        seen_ids.add(record["item_id"])
        if record["sku"]:
            key = record["sku"].casefold()
            if key in seen_skus:
                raise InventoryError(f"sku {record['sku']!r} is saved twice")
            seen_skus.add(key)
        out.append(record)
    return out


def _check_sku(records, sku, item_id):
    if not sku:
        return
    key = sku.casefold()
    if any(r["sku"] and r["sku"].casefold() == key and r["item_id"] != item_id for r in records):
        raise InventoryError(f"another item already uses SKU {sku!r}. Nothing was saved.")


def _find(records, item_id):
    for record in records:
        if record["item_id"] == item_id:
            return record
    raise InventoryError(f"item {item_id!r} does not exist. Nothing was saved.")


def _plain(record):
    """The normalized record with a plain list of movements, ready for the records codec."""
    plain = dict(record)
    plain["movements"] = [dict(move) for move in record["movements"]]
    return plain


# --- pure views ------------------------------------------------------------

def stock_value(item):
    """Stock value of one item: quantity on hand times average cost, in money (2 decimal places)."""
    try:
        on_hand = Decimal(str(item["on_hand"]))
        avg = Decimal(str(item["average_cost"]))
    except (KeyError, TypeError, InvalidOperation):
        raise InventoryError("a stock value needs an item with on_hand and average_cost") from None
    return (on_hand * avg).quantize(_CENT, rounding=ROUND_HALF_UP)


def below_reorder(item):
    """True for a tracked item whose quantity on hand is below its reorder point."""
    if not item.get("track_stock"):
        return False
    return Decimal(str(item["on_hand"])) < Decimal(str(item["reorder_point"]))


def item_history(item):
    """Saved movements of one item, in the order they were recorded."""
    return tuple(dict(move) for move in item.get("movements", ()))


def totals(items):
    """Totals over saved items: stock value, item count and items below their reorder point."""
    value = Decimal("0.00")
    below = 0
    count = 0
    for item in items:
        count += 1
        if item.get("track_stock"):
            value += stock_value(item)
        if below_reorder(item):
            below += 1
    return {"value": value.quantize(_CENT, rounding=ROUND_HALF_UP), "count": count, "below_reorder": below}


def sale_cost(item, quantity):
    """Cost of goods sold for selling quantity units at the current average cost. Does not change stock."""
    qty = _nonneg(quantity, "Quantity")
    if qty <= 0:
        raise InventoryError("Quantity must be more than zero. Nothing was changed.")
    if not item.get("track_stock"):
        raise InventoryError("Only tracked product items have a sale cost. Nothing was changed.")
    on_hand = Decimal(str(item["on_hand"]))
    if qty > on_hand:
        raise InventoryError(f"Cannot sell {_qty_text(qty)} because only {_qty_text(on_hand)} are on hand. "
                             "Nothing was changed.")
    return (qty * Decimal(str(item["average_cost"]))).quantize(_CENT, rounding=ROUND_HALF_UP)


def _view(record):
    view = dict(record)
    view["movements"] = tuple(record["movements"])
    view["stock_value"] = _money_text(stock_value(record))
    view["below_reorder"] = below_reorder(record)
    return view


# --- store operations ------------------------------------------------------

def list_items(store):
    """All saved items in saved order, validated. Raises InventoryError when saved data is damaged."""
    return [_view(record) for record in _validated(load_state(store).get(GROUP, []))]


def create_item(store, fields):
    """Validate and save one inventory item. Returns the saved item view."""
    if not isinstance(fields, dict):
        raise InventoryError("item fields must be a mapping. Nothing was saved.")
    kind = fields.get("kind", "product")
    raw = {
        "item_id": fields.get("item_id") or uuid4().hex,
        "sku": fields.get("sku", ""),
        "name": fields.get("name", ""),
        "kind": kind,
        "sale_account_id": fields.get("sale_account_id", ""),
        "purchase_account_id": fields.get("purchase_account_id", ""),
        "track_stock": fields.get("track_stock", kind == "product"),
        "reorder_point": fields.get("reorder_point", "0") or "0",
        "on_hand": "0",
        "average_cost": "0",
        "movements": [],
        "inventory_account_id": fields.get("inventory_account_id", ""),
        "cogs_account_id": fields.get("cogs_account_id", ""),
        "adjustment_account_id": fields.get("adjustment_account_id", ""),
        "payable_account_id": fields.get("payable_account_id", ""),
    }
    record = _item(raw)
    if "on_hand" in fields or "average_cost" in fields or "movements" in fields:
        raise InventoryError("Stock quantity and cost change only by stock movements. Nothing was saved.")

    def mutate(items):
        current = _validated(items)
        if any(r["item_id"] == record["item_id"] for r in current):
            raise InventoryError(f"item {record['item_id']!r} already exists. Nothing was saved.")
        _check_sku(current, record["sku"], record["item_id"])
        return current + [_plain(record)], _view(record)

    return update_group(store, GROUP, list, mutate)


def update_item(store, item_id, fields):
    """Edit the descriptive fields of one saved item. Quantity and average cost change only by movements."""
    if not isinstance(fields, dict):
        raise InventoryError("item fields must be a mapping. Nothing was saved.")
    for key in ("on_hand", "average_cost", "movements", "stock_value"):
        if key in fields:
            raise InventoryError("Stock quantity and cost change only by stock movements. Nothing was saved.")
    unknown = set(fields) - set(_EDITABLE)
    if unknown:
        raise InventoryError(f"unknown item field {sorted(unknown)[0]!r}. Nothing was saved.")

    def mutate(items):
        current = _validated(items)
        record = _find(current, item_id)
        merged = dict(record)
        for key in _EDITABLE:
            if key in fields:
                merged[key] = fields[key]
        if merged["kind"] != record["kind"] and record["movements"]:
            raise InventoryError("An item with stock movements cannot change between product and service. "
                                 "Nothing was saved.")
        updated = _item(merged)
        _check_sku(current, updated["sku"], item_id)
        replaced = [_plain(updated) if r["item_id"] == item_id else _plain(r) for r in current]
        return replaced, _view(updated)

    return update_group(store, GROUP, list, mutate)


def delete_item(store, item_id):
    """Remove one item that has no stock movements. Returns the removed item view."""

    def mutate(items):
        current = _validated(items)
        record = _find(current, item_id)
        if record["movements"]:
            raise InventoryError("An item with stock movements cannot be deleted. Nothing was saved.")
        kept = [_plain(r) for r in current if r["item_id"] != item_id]
        return kept, _view(record)

    return update_group(store, GROUP, list, mutate)


def _require_tracked(record, action):
    if not record["track_stock"]:
        raise InventoryError(f"Only tracked product items can {action}. Nothing was saved.")


def _append_movement(store, item_id, action, compute):
    """Load, find the item, require tracked stock, compute the updated record, validate and save."""
    def mutate(items):
        current = _validated(items)
        record = _find(current, item_id)
        _require_tracked(record, action)
        updated = _item(compute(record))
        replaced = [_plain(updated) if r["item_id"] == item_id else _plain(r) for r in current]
        return replaced, _view(updated)

    return update_group(store, GROUP, list, mutate)


# --- ledger posting (optional, when service and posting accounts are set) ---

def _posting_splits(record, movement, value_change):
    """(account, signed text) splits for one stock movement. Refuses when the needed accounts are not set."""
    kind = movement["type"]
    inventory_acct = record["inventory_account_id"]
    cogs = record["cogs_account_id"]
    adjustment = record["adjustment_account_id"] or cogs
    payable = record.get("payable_account_id", "")
    if kind == "issue":
        needed = (("inventory asset account", inventory_acct), ("COGS account", cogs))
        debit = cogs
    elif kind == "receive" and payable:
        needed = (("inventory asset account", inventory_acct), ("payable account", payable))
        debit = inventory_acct
    else:
        needed = (("inventory asset account", inventory_acct), ("adjustment or COGS account", adjustment))
        debit = inventory_acct if value_change > 0 else adjustment
    missing = [label for label, value in needed if not value]
    if missing:
        if len(missing) == 2:
            text = f"{missing[0]} and {missing[1]}"
        else:
            text = missing[0]
        raise InventoryError(f"Set the {text} on this item before posting stock. Nothing was saved.")
    amount = _money_text(abs(Decimal(value_change)))
    credit = "-" + amount
    if kind == "issue" or (kind == "adjust" and value_change < 0):
        return ((debit, amount), (inventory_acct, credit))
    if kind == "receive" and payable:
        return ((inventory_acct, amount), (payable, credit))
    return ((inventory_acct, amount), (adjustment, credit))


def _replace_item(store, item_id, updated):
    """Save an already computed item record in place and return its view."""
    def mutate(items):
        current = _validated(items)
        _find(current, item_id)
        replaced = [_plain(updated) if r["item_id"] == item_id else _plain(r) for r in current]
        return replaced, _view(updated)

    return update_group(store, GROUP, list, mutate)


def _posted_movement(store, item_id, action, compute, service, actor):
    """Compute one movement and, with a service and posting accounts, post one journal for it.
    Nothing is saved or posted on a refusal. An identical repeat of the last posted movement is a
    retry and adds nothing. A zero-value movement is recorded without a journal."""
    current = _validated(load_state(store).get(GROUP, []))
    record = _find(current, item_id)
    _require_tracked(record, action)
    updated = _item(compute(record))
    movement = updated["movements"][-1]
    base = _base_movement(movement)
    last = record["movements"][-1] if record["movements"] else None
    if last is not None and last.get("posted") is True and _base_movement(last) == base:
        return _view(record)  # identical repeat of the last posted movement: retry adds nothing
    value = Decimal(movement["value_change"])
    if value == 0:
        return _replace_item(store, item_id, updated)  # nothing to post for a zero value
    index = len(record["movements"])
    metadata = CompanyStore(store.path).read().metadata
    command_id = str(uuid5(NAMESPACE_URL, f"aera-inventory:{metadata['company_id']}:{item_id}:{index}"))
    splits = _posting_splits(record, movement, value)
    existing = next((p for p in read_postings(store) if p["command_id"] == command_id), None)
    if existing is None:
        description = f"Inventory {movement['type']}: {record['name']}"
        if movement["reference"]:
            description += f" - {movement['reference']}"
        command = PostingCommand(command_id, metadata["company_id"], movement["date"],
                                  metadata.get("currency", "USD"), description[:300],
                                  tuple(SplitInput(account, text) for account, text in splits))
        try:
            post_and_record(service, store.path, command, actor=actor)
        except (ValueError, PermissionError) as error:
            raise InventoryError(f"Posting refused: {error}. Nothing was saved.") from None
    updated["movements"] = list(updated["movements"][:-1]) + [dict(base, command_id=command_id, posted=True)]
    updated = _item(updated)
    return _replace_item(store, item_id, updated)


def receive_stock(store, item_id, quantity, unit_cost, date, reference="", memo="", *, service=None,
                  actor=ACTOR):
    """Receive quantity units at unit_cost. Blends the cost into the weighted average cost.
    With service and posting accounts set, posts debit inventory / credit the payable account when set,
    else the adjustment account when set, else COGS."""
    qty = _nonneg(quantity, "Quantity received")
    if qty <= 0:
        raise InventoryError("Quantity received must be more than zero. Nothing was saved.")
    cost = _nonneg(unit_cost, "Unit cost")
    day = _iso_date(date, "Date")
    ref = _text(reference, "Reference", 200)
    note = _text(memo, "Memo", 200)

    def compute(record):
        on_hand = Decimal(record["on_hand"])
        avg = Decimal(record["average_cost"])
        new_qty = on_hand + qty
        new_avg = ((on_hand * avg + qty * cost) / new_qty).quantize(_AVG, rounding=ROUND_HALF_UP)
        value_change = (qty * cost).quantize(_CENT, rounding=ROUND_HALF_UP)
        move = {"date": day, "type": "receive", "quantity": _qty_text(qty), "unit_cost": _avg_text(cost),
                "reference": ref, "value_change": _money_text(value_change), "memo": note}
        updated = dict(record)
        updated["on_hand"] = _qty_text(new_qty)
        updated["average_cost"] = _avg_text(new_avg)
        updated["movements"] = list(record["movements"]) + [move]
        return updated

    if service is None:
        return _append_movement(store, item_id, "receive stock", compute)
    return _posted_movement(store, item_id, "receive stock", compute, service, actor)


def billable_receives(item):
    """Unlinked received movements of one item, with their movement index, oldest first."""
    rows = []
    for index, move in enumerate(item.get("movements", ())):
        if move.get("type") == "receive" and not move.get("bill_id") and Decimal(move["value_change"]) > 0:
            rows.append({"index": index, "date": move["date"], "quantity": move["quantity"],
                         "unit_cost": move["unit_cost"], "value_change": move["value_change"],
                         "reference": move["reference"]})
    return rows


def create_bill_for_receive(store, item_id, movement_index, vendor_id, *, terms=""):
    """Create one saved vendor bill for one received stock movement and link it to that movement.
    The bill amount is the movement value; record only, nothing is posted and stock does not change."""
    from aera import party_book
    current = _validated(load_state(store).get(GROUP, []))
    record = _find(current, item_id)
    if type(movement_index) is not int or not 0 <= movement_index < len(record["movements"]):
        raise InventoryError("Choose a receive movement that exists. Nothing was saved.")
    movement = record["movements"][movement_index]
    if movement["type"] != "receive":
        raise InventoryError("Only a received movement can be billed. Nothing was saved.")
    value = Decimal(movement["value_change"])
    if value <= 0:
        raise InventoryError("A zero-value receive cannot be billed. Nothing was saved.")
    if movement.get("bill_id"):
        raise InventoryError(f"This receive is already linked to bill {movement['bill_id']}. Nothing was saved.")
    if not isinstance(vendor_id, str) or not vendor_id.strip():
        raise InventoryError("Choose a vendor first. Nothing was saved.")
    vendor_id = vendor_id.strip()
    parties = party_book.list_parties(store)
    vendor = next((p for p in parties if p["id"] == vendor_id), None)
    if vendor is None:
        raise InventoryError("That vendor does not exist in this company. Nothing was saved.")
    if vendor["kind"] != "vendor":
        raise InventoryError("A bill needs a vendor; choose a vendor record. Nothing was saved.")
    amount = _money_text(value)
    qty = _qty_text(Decimal(movement["quantity"]))
    unit = Decimal(movement["unit_cost"]) if movement["unit_cost"] else Decimal("0")
    unit_text = _qty_text(unit)
    description = f"{record['name']} - {qty} at {unit_text}"[:200]
    try:
        bill_id = party_book.create_document(store, "AP", vendor_id, amount, movement["date"],
                                             terms=terms or None, lines=[(description, amount)])
    except (party_book.RecordError, ValueError) as error:
        raise InventoryError(str(error)) from None
    current = _validated(load_state(store).get(GROUP, []))
    record = _find(current, item_id)
    moves = [dict(move) for move in record["movements"]]
    moves[movement_index]["bill_id"] = bill_id
    updated = dict(record)
    updated["movements"] = moves
    updated = _item(updated)
    _replace_item(store, item_id, updated)
    return bill_id


def issue_stock(store, item_id, quantity, date, reference="", memo="", *, service=None, actor=ACTOR):
    """Issue quantity units out of stock at the current average cost. The average cost is unchanged.
    With service and posting accounts set, posts debit COGS / credit inventory."""
    qty = _nonneg(quantity, "Quantity issued")
    if qty <= 0:
        raise InventoryError("Quantity issued must be more than zero. Nothing was saved.")
    day = _iso_date(date, "Date")
    ref = _text(reference, "Reference", 200)
    note = _text(memo, "Memo", 200)

    def compute(record):
        on_hand = Decimal(record["on_hand"])
        if qty > on_hand:
            raise InventoryError(f"Cannot issue {_qty_text(qty)} because only {_qty_text(on_hand)} are on hand. "
                                 "Nothing was saved.")
        avg = Decimal(record["average_cost"])
        cost = (qty * avg).quantize(_CENT, rounding=ROUND_HALF_UP)
        move = {"date": day, "type": "issue", "quantity": _qty_text(-qty), "unit_cost": "",
                "reference": ref, "value_change": _money_text(-cost), "memo": note}
        updated = dict(record)
        updated["on_hand"] = _qty_text(on_hand - qty)
        updated["movements"] = list(record["movements"]) + [move]
        return updated

    if service is None:
        return _append_movement(store, item_id, "issue stock", compute)
    return _posted_movement(store, item_id, "issue stock", compute, service, actor)


def adjust_stock(store, item_id, counted_quantity, date, reason, memo="", *, service=None, actor=ACTOR):
    """Set the quantity on hand to a physical count at the current average cost.
    The reason is saved as the movement reference. With service and posting accounts set, an increase
    posts debit inventory / credit adjustment (else COGS); a decrease posts the reverse."""
    counted = _nonneg(counted_quantity, "Counted quantity")
    day = _iso_date(date, "Date")
    why = _text(reason, "Reason", 200, required=True)
    note = _text(memo, "Memo", 200)

    def compute(record):
        on_hand = Decimal(record["on_hand"])
        difference = counted - on_hand
        if difference == 0:
            raise InventoryError("Counted quantity equals the quantity on hand. Nothing was saved.")
        avg = Decimal(record["average_cost"])
        value_change = (difference * avg).quantize(_CENT, rounding=ROUND_HALF_UP)
        move = {"date": day, "type": "adjust", "quantity": _qty_text(difference), "unit_cost": "",
                "reference": why, "value_change": _money_text(value_change), "memo": note}
        updated = dict(record)
        updated["on_hand"] = _qty_text(counted)
        updated["movements"] = list(record["movements"]) + [move]
        return updated

    if service is None:
        return _append_movement(store, item_id, "adjust stock", compute)
    return _posted_movement(store, item_id, "adjust stock", compute, service, actor)
