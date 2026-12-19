"""Low-stock reorder report and optional purchase order creation.

Reads saved inventory items (records group "inventory") and lists tracked items below their
reorder point. The shortfall is the factual difference reorder_point - on_hand; no order quantity
rule or cost is invented. `create_po_for_item` saves one purchase order through
aera.purchases.create_po with a caller-typed quantity and unit cost. Nothing posts to the ledger.
"""
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from aera import inventory, party_book, purchases
from aera.inventory import InventoryError
from aera.party_book import RecordError
from aera.purchases import PurchaseError

CENT = Decimal("0.01")


class ReorderError(ValueError):
    """Refused with a reason. Nothing was written when this is raised."""


def _decimal(value, label):
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise ReorderError(f"{label} must be a number. Nothing was saved.")
    try:
        number = Decimal(str(value).strip())
    except InvalidOperation:
        raise ReorderError(f"{label} must be a number. Nothing was saved.") from None
    if not number.is_finite():
        raise ReorderError(f"{label} must be finite. Nothing was saved.")
    return number


def low_stock(store):
    """Tracked items below their reorder point, sorted by largest shortfall then name.

    Each row: item_id, sku, name, on_hand, reorder_point, average_cost, shortfall, stock_value.
    on_hand, reorder_point and shortfall are quantities; average_cost and stock_value are money.
    """
    try:
        items = inventory.list_items(store)
    except InventoryError as error:
        raise ReorderError(str(error)) from None
    rows = []
    for item in items:
        if not item.get("below_reorder"):
            continue
        on_hand = Decimal(str(item["on_hand"]))
        reorder_point = Decimal(str(item["reorder_point"]))
        rows.append({
            "item_id": item["item_id"],
            "sku": item["sku"],
            "name": item["name"],
            "on_hand": on_hand,
            "reorder_point": reorder_point,
            "average_cost": Decimal(str(item["average_cost"])),
            "shortfall": reorder_point - on_hand,
            "stock_value": Decimal(str(item["stock_value"])),
        })
    rows.sort(key=lambda row: (-row["shortfall"], row["name"].casefold()))
    return rows


def create_po_for_item(store, item_id, vendor_id, quantity, unit_cost, date_text, terms=""):
    """Save one purchase order for an item with a caller-typed quantity and unit cost.

    Returns the saved purchase order number (PO-0001, ...). Never posts to the ledger.
    """
    try:
        items = inventory.list_items(store)
    except InventoryError as error:
        raise ReorderError(str(error)) from None
    item = next((row for row in items if row["item_id"] == item_id), None)
    if item is None:
        raise ReorderError("Choose an item that exists in this company. Nothing was saved.")
    if not item.get("track_stock"):
        raise ReorderError("Only tracked product items can be reordered. Nothing was saved.")
    try:
        parties = party_book.list_parties(store)
    except RecordError as error:
        raise ReorderError(str(error)) from None
    if not isinstance(vendor_id, str) or not vendor_id.strip():
        raise ReorderError("Choose a vendor. Nothing was saved.")
    vendor = next((p for p in parties if p["id"] == vendor_id.strip()), None)
    if vendor is None or vendor["kind"] != "vendor":
        raise ReorderError("Choose a vendor that exists in this company. Nothing was saved.")
    qty = _decimal(quantity, "Quantity")
    if qty <= 0:
        raise ReorderError("Quantity must be more than zero. Nothing was saved.")
    if qty.as_tuple().exponent < -6:
        raise ReorderError("Quantity can have at most six decimal places. Nothing was saved.")
    cost = _decimal(unit_cost, "Unit cost")
    if cost < 0:
        raise ReorderError("Unit cost cannot be negative. Nothing was saved.")
    if cost.as_tuple().exponent < -2:
        raise ReorderError("Unit cost can have at most two decimal places. Nothing was saved.")
    amount = (qty * cost).quantize(CENT, rounding=ROUND_HALF_UP)
    if amount <= 0:
        raise ReorderError("The purchase order amount must be more than zero. Nothing was saved.")
    if not isinstance(date_text, str):
        raise ReorderError("Date must be YYYY-MM-DD. Nothing was saved.")
    day = date_text.strip()
    try:
        date.fromisoformat(day)
    except ValueError:
        raise ReorderError("Date must be YYYY-MM-DD. Nothing was saved.") from None
    if terms is None:
        terms = ""
    if not isinstance(terms, str):
        raise ReorderError("Terms must be text. Nothing was saved.")
    if len(terms.strip()) > 100:
        raise ReorderError("Terms can be at most 100 characters. Nothing was saved.")
    label = f"{item['name']} ({item['sku']})" if item.get("sku") else item["name"]
    try:
        record = purchases.create_po(store, {
            "vendor_id": vendor["id"], "date": day, "terms": terms.strip(),
            "lines": [[label[:200], format(amount, "f")]],
        })
    except PurchaseError as error:
        raise ReorderError(str(error)) from None
    return record["po_id"]
