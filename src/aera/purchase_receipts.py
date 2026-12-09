"""Durable, retry-safe coordination of approved PO receipts into inventory."""
from contextlib import closing
from datetime import date
from decimal import Decimal, InvalidOperation
import json
import sqlite3
from types import MappingProxyType

from .ar_ap import ArApBook, DocumentError
from .inventory import InventoryBook, InventoryError
from .provenance import content_hash


class PurchaseReceiptError(ValueError):
    pass


def _quantity(value, label):
    if not isinstance(value, str):
        raise PurchaseReceiptError(f"{label} must be an exact decimal string.")
    try:
        amount = Decimal(value)
    except InvalidOperation as error:
        raise PurchaseReceiptError(f"{label} is invalid.") from error
    if not amount.is_finite() or amount <= 0:
        raise PurchaseReceiptError(f"{label} must be positive and finite.")
    return amount


class SQLitePurchaseReceiptStore:
    """Persist receipt reservations before stock mutation, then finalize evidence."""

    def __init__(self, path):
        try:
            self._path = str(path)
            if not self._path.strip():
                raise ValueError
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    connection.execute(
                        "CREATE TABLE IF NOT EXISTS purchase_receipts ("
                        "receipt_id TEXT PRIMARY KEY, po_id TEXT NOT NULL, intent_hash TEXT NOT NULL, "
                        "intent_payload TEXT NOT NULL, receipt_hash TEXT, receipt_payload TEXT, "
                        "status TEXT NOT NULL CHECK(status IN ('pending','completed')))")
        except (OSError, sqlite3.Error, TypeError, ValueError) as error:
            raise PurchaseReceiptError("Durable purchase-receipt storage could not be opened.") from error

    @staticmethod
    def _encode(value):
        payload = json.dumps(value, ensure_ascii=False, allow_nan=False,
                             sort_keys=True, separators=(",", ":"))
        return content_hash(value), payload

    def begin(self, receipt_id, po_id, intent):
        digest, payload = self._encode(intent)
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    connection.execute("BEGIN IMMEDIATE")
                    row = connection.execute(
                        "SELECT po_id,intent_hash,intent_payload,status FROM purchase_receipts WHERE receipt_id=?",
                        (receipt_id,)).fetchone()
                    if row:
                        if row[0] != po_id or row[1] != digest:
                            raise PurchaseReceiptError("Receipt ID was reused with different PO or quantities.")
                        if content_hash(json.loads(row[2])) != row[1]:
                            raise PurchaseReceiptError("Durable purchase receipt failed its integrity check.")
                        return row[3]
                    existing = connection.execute(
                        "SELECT intent_hash,intent_payload FROM purchase_receipts WHERE po_id=?", (po_id,)).fetchall()
                    received = {}
                    for old_digest, old_payload in existing:
                        old = json.loads(old_payload)
                        if content_hash(old) != old_digest:
                            raise PurchaseReceiptError("A prior durable purchase receipt is corrupt.")
                        for line in old["lines"]:
                            number = str(line["po_line_number"])
                            received[number] = received.get(number, Decimal("0")) + Decimal(line["quantity"])
                    for line in intent["lines"]:
                        number = str(line["po_line_number"])
                        total = received.get(number, Decimal("0")) + Decimal(line["quantity"])
                        if total > Decimal(line["ordered_quantity"]):
                            raise PurchaseReceiptError("Receipt quantity exceeds the PO line quantity.")
                        received[number] = total
                    connection.execute(
                        "INSERT INTO purchase_receipts(receipt_id,po_id,intent_hash,intent_payload,status) "
                        "VALUES(?,?,?,?, 'pending')", (receipt_id, po_id, digest, payload))
            return "pending"
        except PurchaseReceiptError:
            raise
        except (sqlite3.Error, json.JSONDecodeError, TypeError, ValueError) as error:
            raise PurchaseReceiptError("Purchase-receipt intent could not be reserved.") from error

    def complete(self, receipt_id, receipt):
        digest, payload = self._encode(receipt)
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    connection.execute("BEGIN IMMEDIATE")
                    row = connection.execute(
                        "SELECT intent_hash,intent_payload,receipt_hash,receipt_payload,status "
                        "FROM purchase_receipts WHERE receipt_id=?",
                        (receipt_id,)).fetchone()
                    if row is None:
                        raise PurchaseReceiptError("Purchase-receipt intent was not found.")
                    intent = json.loads(row[1])
                    if (content_hash(intent) != row[0] or
                            any(receipt.get(field) != intent.get(field) for field in (
                                "purchase_order_id", "receipt_id", "source_id", "received_on", "lines")) or
                            receipt.get("status") != "completed" or
                            receipt.get("inventory_movement_ids") != [
                                line["movement_id"] for line in intent["lines"]]):
                        raise PurchaseReceiptError("Completion evidence does not match its reserved intent.")
                    if row[4] == "completed":
                        prior = json.loads(row[3])
                        if content_hash(prior) != row[2] or prior != receipt:
                            raise PurchaseReceiptError("Completed purchase receipt conflicts with retry evidence.")
                        return prior
                    connection.execute(
                        "UPDATE purchase_receipts SET receipt_hash=?,receipt_payload=?,status='completed' "
                        "WHERE receipt_id=?", (digest, payload, receipt_id))
            return receipt
        except PurchaseReceiptError:
            raise
        except (sqlite3.Error, json.JSONDecodeError, TypeError, ValueError) as error:
            raise PurchaseReceiptError("Purchase receipt could not be finalized.") from error

    def get(self, receipt_id):
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                row = connection.execute(
                    "SELECT intent_hash,intent_payload,receipt_hash,receipt_payload,status "
                    "FROM purchase_receipts WHERE receipt_id=?",
                    (receipt_id,)).fetchone()
            if row is None:
                return None
            value = json.loads(row[3] if row[4] == "completed" else row[1])
            digest = row[2] if row[4] == "completed" else row[0]
            if content_hash(value) != digest:
                raise PurchaseReceiptError("Durable purchase receipt failed its integrity check.")
            return MappingProxyType({"status": row[4], "record": value})
        except PurchaseReceiptError:
            raise
        except (sqlite3.Error, json.JSONDecodeError, TypeError, ValueError) as error:
            raise PurchaseReceiptError("Purchase receipt could not be read.") from error


class PurchaseReceiptService:
    def __init__(self, store):
        if not isinstance(store, SQLitePurchaseReceiptStore):
            raise PurchaseReceiptError("Receipt coordination requires SQLitePurchaseReceiptStore.")
        self._store = store

    def receive(self, ar_book, inventory_book, purchase_order_id, receipt_id, lines, *,
                source_id, received_on):
        if not isinstance(ar_book, ArApBook) or ar_book._store is None:
            raise PurchaseReceiptError("Receipts require a durable AR/AP book.")
        if not isinstance(inventory_book, InventoryBook) or inventory_book._store is None:
            raise PurchaseReceiptError("Receipts require durable inventory storage.")
        po_id = purchase_order_id.strip() if isinstance(purchase_order_id, str) else ""
        receipt_key = receipt_id.strip() if isinstance(receipt_id, str) else ""
        source_key = source_id.strip() if isinstance(source_id, str) else ""
        if not po_id or not receipt_key or not source_key:
            raise PurchaseReceiptError("PO, receipt and source IDs are required.")
        if type(received_on) is not date:
            raise PurchaseReceiptError("Receipt date must be a calendar date.")
        try:
            ar_book.require_document_approved(po_id, "purchase_order")
            po = ar_book.document_snapshot(po_id)
        except DocumentError as error:
            raise PurchaseReceiptError(str(error)) from error
        if not po.lines:
            raise PurchaseReceiptError("An itemized, approved purchase order is required.")
        if not isinstance(lines, (tuple, list)) or not lines:
            raise PurchaseReceiptError("At least one PO line must be received.")
        by_number = {line["line_number"]: line for line in po.lines}
        normalized, movements = [], []
        seen = set()
        allowed = {"po_line_number", "quantity", "lot_id", "expires_on", "serial_ids"}
        for values in lines:
            if not isinstance(values, dict) or set(values) - allowed or not {"po_line_number", "quantity"} <= set(values):
                raise PurchaseReceiptError("Purchase receipt line fields are invalid.")
            number = values["po_line_number"]
            if type(number) is not int or number not in by_number or number in seen:
                raise PurchaseReceiptError("PO line number is invalid or repeated.")
            seen.add(number)
            ordered = by_number[number]
            quantity = _quantity(values["quantity"], "Receipt quantity")
            lot_id = values.get("lot_id")
            expires_on = values.get("expires_on")
            serial_ids = values.get("serial_ids")
            try:
                tracking = inventory_book.item_tracking(ordered["item_id"])
            except InventoryError as error:
                raise PurchaseReceiptError(str(error)) from error
            if lot_id is not None and (not isinstance(lot_id, str) or not lot_id.strip()):
                raise PurchaseReceiptError("Lot ID must be nonempty when supplied.")
            if expires_on is not None and type(expires_on) is not date:
                raise PurchaseReceiptError("Lot expiration must be a calendar date.")
            if tracking["lot_tracked"] and lot_id is None:
                raise PurchaseReceiptError("A lot-tracked PO item requires a lot ID.")
            if not tracking["lot_tracked"] and (lot_id is not None or expires_on is not None):
                raise PurchaseReceiptError("Lot details require a lot-tracked PO item.")
            if serial_ids is None:
                serials = ()
            elif isinstance(serial_ids, (tuple, list)) and all(
                    isinstance(value, str) and value.strip() for value in serial_ids):
                serials = tuple(value.strip() for value in serial_ids)
                if len(serials) != len(set(serials)):
                    raise PurchaseReceiptError("Serial IDs must be unique within a receipt line.")
            else:
                raise PurchaseReceiptError("Serial IDs must be a sequence of nonempty strings.")
            if tracking["serial_tracked"]:
                if quantity != quantity.to_integral_value() or len(serials) != int(quantity):
                    raise PurchaseReceiptError("Serial-tracked receipts require one serial per whole unit.")
            elif serials:
                raise PurchaseReceiptError("Serial IDs require a serial-tracked PO item.")
            line_source = f"{source_key}:line:{number}"
            movement_id = f"{receipt_key}:line:{number}"
            normalized.append({"po_line_number": number, "item_id": ordered["item_id"],
                               "quantity": format(quantity, "f"),
                               "ordered_quantity": ordered["quantity"],
                               "unit_cost": ordered["unit_price"], "source_id": line_source,
                               "movement_id": movement_id,
                               "lot_id": lot_id.strip() if isinstance(lot_id, str) else lot_id,
                               "expires_on": expires_on.isoformat() if expires_on else None,
                               "serial_ids": list(serials)})
            movements.append({"kind": "receipt", "movement_id": movement_id,
                              "item_id": ordered["item_id"], "quantity": format(quantity, "f"),
                              "unit_cost": ordered["unit_price"], "source_id": line_source,
                              "job_id": po.project_id,
                              "lot_id": lot_id.strip() if isinstance(lot_id, str) else lot_id,
                              "expires_on": expires_on, "occurred_on": received_on,
                              "serial_ids": serials})
        intent = {"purchase_order_id": po_id, "receipt_id": receipt_key,
                  "source_id": source_key, "received_on": received_on.isoformat(),
                  "lines": normalized}
        status = self._store.begin(receipt_key, po_id, intent)
        existing = self._store.get(receipt_key)
        if status == "completed":
            return MappingProxyType(existing["record"])
        try:
            results = inventory_book.record_batch(movements)
        except InventoryError as error:
            raise PurchaseReceiptError(f"Inventory receipt was not recorded: {error}") from error
        record = {**intent, "status": "completed",
                  "inventory_movement_ids": [row["movement_id"] for row in results]}
        return MappingProxyType(self._store.complete(receipt_key, record))
