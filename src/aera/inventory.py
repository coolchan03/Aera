"""Scoped source-backed inventory quantities, costs, and job links."""
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from types import MappingProxyType
from contextlib import closing
import json
import sqlite3
from functools import wraps
from collections.abc import Mapping
from .provenance import content_hash


class InventoryError(ValueError):
    pass


class SQLiteInventoryStore:
    """Integrity-checked inventory snapshots with optimistic revisions."""

    def __init__(self, path):
        try:
            self._path = str(path)
            if not self._path.strip():
                raise ValueError
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    connection.execute(
                        "CREATE TABLE IF NOT EXISTS inventory_state ("
                        "book_id TEXT PRIMARY KEY, revision INTEGER NOT NULL, "
                        "payload_hash TEXT NOT NULL, payload TEXT NOT NULL)")
        except (OSError, sqlite3.Error, TypeError, ValueError) as error:
            raise InventoryError("Durable inventory storage could not be opened.") from error

    def load(self, book_id):
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                row = connection.execute(
                    "SELECT revision,payload_hash,payload FROM inventory_state WHERE book_id=?",
                    (book_id,)).fetchone()
            if row is None:
                return None
            revision, digest, payload = row
            value = json.loads(payload)
            if content_hash(value) != digest:
                raise InventoryError("Durable inventory snapshot failed its integrity check.")
            return revision, value
        except InventoryError:
            raise
        except (sqlite3.Error, json.JSONDecodeError, TypeError, ValueError) as error:
            raise InventoryError("Durable inventory snapshot could not be read.") from error

    def save(self, book_id, expected_revision, value):
        try:
            payload = json.dumps(value, ensure_ascii=False, allow_nan=False,
                                 sort_keys=True, separators=(",", ":"))
            digest = content_hash(value)
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    connection.execute("BEGIN IMMEDIATE")
                    row = connection.execute(
                        "SELECT revision FROM inventory_state WHERE book_id=?", (book_id,)).fetchone()
                    current = row[0] if row else 0
                    if current != expected_revision:
                        raise InventoryError("Inventory changed since it was loaded; reload before saving.")
                    connection.execute(
                        "INSERT INTO inventory_state VALUES(?,?,?,?) "
                        "ON CONFLICT(book_id) DO UPDATE SET revision=excluded.revision, "
                        "payload_hash=excluded.payload_hash,payload=excluded.payload",
                        (book_id, current + 1, digest, payload))
            return current + 1
        except InventoryError:
            raise
        except (sqlite3.Error, TypeError, ValueError) as error:
            raise InventoryError("Durable inventory snapshot could not be saved.") from error


def _decimal(value, label, positive=False):
    if not isinstance(value, str):
        raise InventoryError(f"{label} must be an exact decimal string.")
    try:
        number = Decimal(value)
    except InvalidOperation as error:
        raise InventoryError(f"{label} is invalid.") from error
    if not number.is_finite() or (number <= 0 if positive else number < 0):
        raise InventoryError(f"{label} is outside its supported range.")
    return number


def _signed_decimal(value, label):
    if not isinstance(value, str):
        raise InventoryError(f"{label} must be an exact decimal string.")
    try:
        number = Decimal(value)
    except InvalidOperation as error:
        raise InventoryError(f"{label} is invalid.") from error
    if not number.is_finite():
        raise InventoryError(f"{label} is invalid.")
    return number


def _freeze(value):
    if isinstance(value, Mapping):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    return value


def _jsonable(value):
    if isinstance(value, (date, Decimal)):
        return value.isoformat() if isinstance(value, date) else format(value, "f")
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (tuple, list, set, frozenset)):
        return [_jsonable(item) for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise InventoryError("Inventory snapshot contains an unsupported value.")


def _identifier(value, label):
    if not isinstance(value, str) or not value.strip():
        raise InventoryError(f"{label} is required.")
    return value.strip()


def _calendar_date(value, label):
    if type(value) is not date:
        raise InventoryError(f"{label} must be a calendar date.")
    return value


class InventoryBook:
    def __init__(self, *, store=None, book_id="default", create=False):
        if store is not None and not isinstance(store, SQLiteInventoryStore):
            raise InventoryError("Inventory storage must use SQLiteInventoryStore.")
        if not isinstance(book_id, str) or not book_id.strip():
            raise InventoryError("Inventory book identity is required.")
        self._store, self._book_id, self._revision = store, book_id.strip(), 0
        self._stale = False
        self._mutation_depth = 0
        self._items = {}
        self._movements = {}
        self._sources = set()
        self._on_hand = {}
        self._lot_tracked = {}
        self._serial_tracked = {}
        self._serial_registry = {}
        self._counts = {}
        self._count_sources = set()
        self._lot_quantities = {}
        self._lot_expirations = {}
        self._last_movement_date = {}
        self._categories = {}
        self._category_parents = {}
        self._item_categories = {}
        self._item_tax_assignments = {}
        self._sales_prices = {}
        self._price_rules = {}
        self._price_quotes = {}
        self._item_vendors = {}
        self._reorder_policies = {}
        self._invoice_cogs_claims = {}
        if store is not None:
            saved = store.load(self._book_id)
            if saved is None and not create:
                raise InventoryError("Durable inventory book was not found.")
            if saved is not None:
                self._revision, payload = saved
                self._restore(payload)

    def _payload(self):
        return {
            "items": {key: {"name": self._items[key], "on_hand": format(self._on_hand[key], "f"),
                            "lot_tracked": self._lot_tracked[key],
                            "serial_tracked": self._serial_tracked[key],
                            "sales_price": format(self._sales_prices[key], "f")}
                      for key in sorted(self._items)},
            "movements": [dict(row) for row in self._movements.values()],
            "counts": {key: _jsonable(self._counts[key]) for key in sorted(self._counts)},
            "categories": {key: {"name": self._categories[key], "parent": self._category_parents[key]}
                           for key in sorted(self._categories)},
            "item_categories": {key: sorted(value) for key, value in sorted(self._item_categories.items())},
            "item_tax_assignments": _jsonable(self._item_tax_assignments),
            "price_rules": _jsonable(self._price_rules), "price_quotes": _jsonable(self._price_quotes),
            "item_vendors": _jsonable(self._item_vendors),
            "reorder_policies": _jsonable(self._reorder_policies),
            "invoice_cogs_claims": _jsonable(self._invoice_cogs_claims),
            "counts_sources": sorted(self._count_sources)}

    def _restore(self, payload):
        try:
            required_fields = {
                    "items", "movements", "counts", "categories", "item_categories",
                    "price_rules", "price_quotes", "item_vendors", "reorder_policies", "counts_sources"}
            optional_fields = {"item_tax_assignments", "invoice_cogs_claims"}
            accepted_shapes = {frozenset(required_fields)}
            accepted_shapes.update(frozenset(required_fields | {field}) for field in optional_fields)
            accepted_shapes.add(frozenset(required_fields | optional_fields))
            if not isinstance(payload, dict) or frozenset(payload) not in accepted_shapes:
                raise ValueError
            for key, item in payload["items"].items():
                if not isinstance(item["name"], str) or type(item["lot_tracked"]) is not bool or type(item["serial_tracked"]) is not bool:
                    raise ValueError
                self._items[key] = item["name"]
                self._on_hand[key] = _decimal(item["on_hand"], "On-hand quantity")
                self._lot_tracked[key], self._serial_tracked[key] = item["lot_tracked"], item["serial_tracked"]
                self._sales_prices[key] = _decimal(item["sales_price"], "Sales price")
            for row in payload["movements"]:
                if not isinstance(row, dict) or row.get("movement_id") in self._movements:
                    raise ValueError
                restored = dict(row)
                restored["serial_ids"] = tuple(restored["serial_ids"])
                self._movements[restored["movement_id"]] = restored
                self._sources.add(restored["source_id"])
                item_id = restored["item_id"]
                if item_id not in self._items:
                    raise ValueError
                when = date.fromisoformat(restored["occurred_on"]) if restored["occurred_on"] else None
                if restored["kind"] == "receipt":
                    amount, cost = Decimal(restored["quantity"]), Decimal(restored["unit_cost"])
                    if restored["lot_id"] is not None:
                        identity = (item_id, restored["lot_id"])
                        expiration = date.fromisoformat(restored["expires_on"]) if restored["expires_on"] else None
                        if identity in self._lot_expirations and self._lot_expirations[identity] != expiration:
                            raise ValueError
                        self._lot_expirations[identity] = expiration
                        self._lot_quantities[identity] = self._lot_quantities.get(identity, Decimal("0")) + amount
                    for serial in restored["serial_ids"]:
                        identity = (item_id, serial)
                        if identity in self._serial_registry:
                            raise ValueError
                        self._serial_registry[identity] = {"status": "on_hand", "lot_id": restored["lot_id"],
                            "expires_on": restored["expires_on"]}
                elif restored["kind"] == "issue":
                    amount = Decimal(restored["quantity"])
                    if restored["lot_id"] is not None:
                        identity = (item_id, restored["lot_id"])
                        self._lot_quantities[identity] -= amount
                    for serial in restored["serial_ids"]:
                        identity = (item_id, serial)
                        if identity not in self._serial_registry or self._serial_registry[identity]["status"] != "on_hand":
                            raise ValueError
                        self._serial_registry[identity]["status"] = "issued"
                else:
                    raise ValueError
                if when is not None and (item_id not in self._last_movement_date or when > self._last_movement_date[item_id]):
                    self._last_movement_date[item_id] = when
            if any(self._on_hand[key] != sum((Decimal(row["quantity"]) * (1 if row["kind"] == "receipt" else -1)
                                               for row in self._movements.values() if row["item_id"] == key), Decimal("0"))
                   for key in self._items):
                raise ValueError
            self._counts = payload["counts"]
            for record in self._counts.values():
                for field in ("counted_on", "completed_on"):
                    if record.get(field) is not None:
                        record[field] = date.fromisoformat(record[field])
            self._count_sources = set(payload["counts_sources"])
            self._categories = {key: value["name"] for key, value in payload["categories"].items()}
            self._category_parents = {key: value["parent"] for key, value in payload["categories"].items()}
            self._item_categories = {key: set(value) for key, value in payload["item_categories"].items()}
            self._item_tax_assignments = {}
            assignment_sources = set()
            for item_id, assignments in payload.get("item_tax_assignments", {}).items():
                if item_id not in self._items or not isinstance(assignments, list):
                    raise ValueError
                restored_assignments = []
                for assignment in assignments:
                    if (not isinstance(assignment, dict) or
                            set(assignment) != {"code_id", "effective_on", "source_id"}):
                        raise ValueError
                    code_id = _identifier(assignment["code_id"], "Tax code ID")
                    source_id = _identifier(assignment["source_id"], "Tax assignment source ID")
                    effective_on = date.fromisoformat(assignment["effective_on"])
                    if source_id in assignment_sources or (restored_assignments and
                            effective_on <= date.fromisoformat(restored_assignments[-1]["effective_on"])):
                        raise ValueError
                    assignment_sources.add(source_id)
                    restored_assignments.append({"code_id": code_id,
                        "effective_on": effective_on.isoformat(), "source_id": source_id})
                self._item_tax_assignments[item_id] = restored_assignments
            self._price_rules = {}
            for key, rule in payload["price_rules"].items():
                restored = dict(rule)
                restored["effective_from"] = date.fromisoformat(rule["effective_from"])
                restored["effective_to"] = date.fromisoformat(rule["effective_to"]) if rule["effective_to"] else None
                for field in ("min_quantity", "max_quantity"):
                    restored[field] = Decimal(rule[field]) if rule[field] is not None else None
                restored["value"] = Decimal(rule["value"])
                restored["category_ids"] = tuple(rule["category_ids"])
                restored["item_ids"] = tuple(rule["item_ids"])
                restored["conditions"] = {name: tuple(values) for name, values in rule["conditions"].items()}
                self._price_rules[key] = restored
            self._price_quotes = {}
            for key, quote in payload["price_quotes"].items():
                fingerprint = quote["_fingerprint"]
                self._price_quotes[key] = {"_fingerprint": (
                    fingerprint[0], Decimal(fingerprint[1]), date.fromisoformat(fingerprint[2]),
                    Decimal(fingerprint[3]) if fingerprint[3] is not None else None,
                    fingerprint[4], tuple(tuple(pair) for pair in fingerprint[5])),
                    "record": _freeze(quote["record"])}
            self._item_vendors = {}
            for item_id, suppliers in payload["item_vendors"].items():
                self._item_vendors[item_id] = {}
                for vendor_id, supplier in suppliers.items():
                    restored = dict(supplier)
                    restored["unit_cost"] = Decimal(restored["unit_cost"])
                    restored["minimum_order_quantity"] = (Decimal(restored["minimum_order_quantity"])
                        if restored["minimum_order_quantity"] is not None else None)
                    self._item_vendors[item_id][vendor_id] = restored
            self._reorder_policies = {key: {field: Decimal(value) for field, value in policy.items()}
                                      for key, policy in payload["reorder_policies"].items()}
            self._invoice_cogs_claims = {}
            claimed_sources = set()
            issue_sources = {row["source_id"] for row in self._movements.values()
                             if row["kind"] == "issue"}
            for invoice_id, claim in payload.get("invoice_cogs_claims", {}).items():
                if (not isinstance(claim, dict) or set(claim) != {"request_hash", "source_ids"} or
                        not isinstance(claim["request_hash"], str) or
                        len(claim["request_hash"]) != 64 or
                        any(char not in "0123456789abcdef" for char in claim["request_hash"]) or
                        not isinstance(claim["source_ids"], list) or not claim["source_ids"]):
                    raise ValueError
                normalized_invoice = _identifier(invoice_id, "Invoice ID")
                sources = tuple(_identifier(source, "Inventory issue source ID")
                                for source in claim["source_ids"])
                if (len(set(sources)) != len(sources) or not set(sources) <= issue_sources or
                        claimed_sources.intersection(sources)):
                    raise ValueError
                claimed_sources.update(sources)
                self._invoice_cogs_claims[normalized_invoice] = {
                    "request_hash": claim["request_hash"], "source_ids": sources}
        except (KeyError, TypeError, ValueError, InvalidOperation) as error:
            raise InventoryError("Durable inventory snapshot is malformed.") from error

    def _save(self):
        if self._store is None:
            return
        if self._stale:
            raise InventoryError("Inventory book is stale; reopen it before writing.")
        try:
            self._revision = self._store.save(self._book_id, self._revision, self._payload())
        except InventoryError:
            self._stale = True
            raise


    @property
    def is_durable(self):
        return self._store is not None

    @property
    def book_id(self):
        return self._book_id

    @property
    def items(self):
        return tuple(MappingProxyType({"item_id": key, "name": self._items[key],
                                       "quantity_on_hand": format(self._on_hand[key], "f")})
                     for key in sorted(self._items))

    @property
    def movements(self):
        return tuple(MappingProxyType(dict(self._movements[key]))
                     for key in sorted(self._movements))

    @property
    def counts(self):
        return tuple(_freeze(self._counts[key]) for key in sorted(self._counts))

    def add_item(self, item_id, name, *, sales_price="0", lot_tracked=False,
                 serial_tracked=False):
        if not all(isinstance(value, str) and value.strip() for value in (item_id, name)):
            raise InventoryError("Item ID and name are required.")
        if type(lot_tracked) is not bool:
            raise InventoryError("Lot-tracked status must be an explicit boolean.")
        if type(serial_tracked) is not bool:
            raise InventoryError("Serial-tracked status must be an explicit boolean.")
        key = item_id.strip()
        if key in self._items:
            raise InventoryError("Item ID already exists.")
        price = _decimal(sales_price, "Sales price")
        self._items[key] = name.strip()
        self._on_hand[key] = Decimal("0")
        self._lot_tracked[key] = lot_tracked
        self._serial_tracked[key] = serial_tracked
        self._sales_prices[key] = price
        return MappingProxyType({"item_id": key, "name": self._items[key]})

    def item_tracking(self, item_id):
        key = _identifier(item_id, "Item ID")
        if key not in self._items:
            raise InventoryError("Item was not found.")
        return MappingProxyType({"item_id": key, "lot_tracked": self._lot_tracked[key],
                                 "serial_tracked": self._serial_tracked[key]})

    def assign_tax_code(self, item_id, code_id, effective_on, *, source_id):
        """Retain a sourced, effective-dated tax-code assignment on a catalog item."""
        item_key = _identifier(item_id, "Item ID")
        code_key = _identifier(code_id, "Tax code ID")
        source_key = _identifier(source_id, "Tax assignment source ID")
        day = _calendar_date(effective_on, "Tax assignment date")
        if item_key not in self._items:
            raise InventoryError("Tax assignment item was not found in the inventory catalog.")
        if any(source_key == row["source_id"] for rows in self._item_tax_assignments.values()
               for row in rows):
            raise InventoryError("Tax assignment source ID was already recorded.")
        assignments = self._item_tax_assignments.get(item_key, [])
        if any(date.fromisoformat(row["effective_on"]) == day for row in assignments):
            raise InventoryError("Item already has a tax-code assignment for this effective date.")
        record = {"code_id": code_key, "effective_on": day.isoformat(), "source_id": source_key}
        self._item_tax_assignments.setdefault(item_key, []).append(record)
        self._item_tax_assignments[item_key].sort(key=lambda row: row["effective_on"])
        return MappingProxyType(dict(record))

    def tax_code_assignment(self, item_id, on_date):
        """Return the active catalog tax assignment, or None before its first date."""
        item_key = _identifier(item_id, "Item ID")
        day = _calendar_date(on_date, "Tax lookup date")
        if item_key not in self._items:
            raise InventoryError("Tax assignment item was not found in the inventory catalog.")
        active = [row for row in self._item_tax_assignments.get(item_key, [])
                  if date.fromisoformat(row["effective_on"]) <= day]
        return MappingProxyType(dict(active[-1])) if active else None

    def add_category(self, category_id, name, *, parent_id=None):
        key = _identifier(category_id, "Category ID")
        if not isinstance(name, str) or not name.strip():
            raise InventoryError("Category name is required.")
        if key in self._categories:
            raise InventoryError("Category ID already exists.")
        parent_key = _identifier(parent_id, "Parent category ID") if parent_id is not None else None
        if parent_key == key or (parent_key is not None and parent_key not in self._categories):
            raise InventoryError("Parent category was not found or would create a cycle.")
        self._categories[key] = name.strip()
        self._category_parents[key] = parent_key
        return MappingProxyType({"category_id": key, "name": self._categories[key],
                                 "parent_id": parent_key})

    @property
    def categories(self):
        return tuple(MappingProxyType({"category_id": key, "name": self._categories[key],
                                       "parent_id": self._category_parents[key]})
                     for key in sorted(self._categories))

    def assign_category(self, item_id, category_id):
        item_key = _identifier(item_id, "Item ID")
        category_key = _identifier(category_id, "Category ID")
        if item_key not in self._items or category_key not in self._categories:
            raise InventoryError("Item or category was not found.")
        self._item_categories.setdefault(item_key, set()).add(category_key)
        return tuple(sorted(self._item_categories[item_key]))

    def add_price_rule(self, rule_id, name, *, effective_from, effective_to=None,
                       category_ids=(), item_ids=(), min_quantity=None, max_quantity=None,
                       action="percent_adjustment", value, priority=0, exclusive=False,
                       customer_ids=(), job_ids=(), class_ids=(), sales_rep_ids=(), vendor_ids=()):
        key = _identifier(rule_id, "Price rule ID")
        if not isinstance(name, str) or not name.strip():
            raise InventoryError("Price rule name is required.")
        start = _calendar_date(effective_from, "Rule start date")
        end = _calendar_date(effective_to, "Rule end date") if effective_to is not None else None
        if end is not None and end < start:
            raise InventoryError("Rule end date cannot precede its start date.")
        if not isinstance(category_ids, (tuple, list, set, frozenset)) or not isinstance(item_ids, (tuple, list, set, frozenset)):
            raise InventoryError("Price rule item and category scopes must be collections.")
        categories = tuple(sorted({_identifier(entry, "Category ID") for entry in category_ids}))
        items = tuple(sorted({_identifier(entry, "Item ID") for entry in item_ids}))
        if any(entry not in self._categories for entry in categories) or any(entry not in self._items for entry in items):
            raise InventoryError("Price rule scope contains an unknown item or category.")
        if not categories and not items:
            raise InventoryError("A price rule must target at least one item or category.")
        conditions = {}
        for field, values in (("customer_id", customer_ids), ("job_id", job_ids),
                              ("class_id", class_ids), ("sales_rep_id", sales_rep_ids),
                              ("vendor_id", vendor_ids)):
            if not isinstance(values, (tuple, list, set, frozenset)):
                raise InventoryError(f"Price rule {field} scope must be a collection.")
            normalized = tuple(sorted({_identifier(entry, field) for entry in values}))
            if normalized:
                conditions[field] = normalized
        if min_quantity is not None:
            min_quantity = _decimal(min_quantity, "Minimum quantity", positive=True)
        if max_quantity is not None:
            max_quantity = _decimal(max_quantity, "Maximum quantity", positive=True)
        if min_quantity is not None and max_quantity is not None and max_quantity < min_quantity:
            raise InventoryError("Maximum quantity cannot be less than minimum quantity.")
        if action not in ("percent_adjustment", "fixed_price", "amount_adjustment"):
            raise InventoryError("Price rule action is unsupported.")
        amount = _signed_decimal(value, "Price rule value")
        if action == "percent_adjustment" and not Decimal("-100") <= amount <= Decimal("100"):
            raise InventoryError("A percentage adjustment cannot exceed 100%.")
        if action == "fixed_price" and amount <= 0:
            raise InventoryError("A fixed price must be greater than zero.")
        if isinstance(priority, bool) or not isinstance(priority, int):
            raise InventoryError("Price rule priority must be an integer.")
        if not isinstance(exclusive, bool):
            raise InventoryError("Exclusive must be a boolean.")
        if key in self._price_rules:
            raise InventoryError("Price rule ID already exists.")
        self._price_rules[key] = {
            "rule_id": key, "name": name.strip(), "effective_from": start,
            "effective_to": end, "category_ids": categories, "item_ids": items,
            "min_quantity": min_quantity, "max_quantity": max_quantity,
            "action": action, "value": amount, "priority": priority,
            "exclusive": exclusive, "conditions": conditions,
        }
        return _freeze(self._price_rules[key])

    def quote_price(self, quote_id, item_id, quantity, quote_date, *, manual_override=None,
                    override_actor=None, customer_id=None, job_id=None, class_id=None,
                    sales_rep_id=None, vendor_id=None):
        quote_key = _identifier(quote_id, "Quote ID")
        item_key = _identifier(item_id, "Item ID")
        if item_key not in self._items:
            raise InventoryError("Item was not found.")
        amount = _decimal(quantity, "Quote quantity", positive=True)
        day = _calendar_date(quote_date, "Quote date")
        override = _decimal(manual_override, "Manual price override") if manual_override is not None else None
        actor = _identifier(override_actor, "Override actor") if override is not None else None
        if override is None and override_actor is not None:
            raise InventoryError("An override actor requires a manual price override.")
        conditions = {}
        for field, value in (("customer_id", customer_id), ("job_id", job_id),
                             ("class_id", class_id), ("sales_rep_id", sales_rep_id),
                             ("vendor_id", vendor_id)):
            if value is not None:
                conditions[field] = _identifier(value, field)
        fingerprint = (item_key, amount, day, override, actor, tuple(sorted(conditions.items())))
        existing = self._price_quotes.get(quote_key)
        if existing is not None:
            if existing["_fingerprint"] != fingerprint:
                raise InventoryError("Quote ID was already used with different price inputs.")
            return existing["record"]

        base_price = self._sales_prices[item_key]
        assigned_categories = self._item_categories.get(item_key, set())
        matching_categories = set(assigned_categories)
        for category_id in tuple(assigned_categories):
            parent_id = self._category_parents[category_id]
            while parent_id is not None:
                matching_categories.add(parent_id)
                parent_id = self._category_parents[parent_id]
        applicable = []
        for rule in self._price_rules.values():
            if day < rule["effective_from"] or (rule["effective_to"] is not None and day > rule["effective_to"]):
                continue
            if rule["item_ids"] and item_key not in rule["item_ids"]:
                continue
            if rule["category_ids"] and not (set(rule["category_ids"]) & matching_categories):
                continue
            if any(conditions.get(field) not in allowed
                   for field, allowed in rule["conditions"].items()):
                continue
            if rule["min_quantity"] is not None and amount < rule["min_quantity"]:
                continue
            if rule["max_quantity"] is not None and amount > rule["max_quantity"]:
                continue
            applicable.append(rule)
        applicable.sort(key=lambda rule: (-rule["priority"], rule["rule_id"]))
        exclusive = next((rule for rule in applicable if rule["exclusive"]), None)
        if exclusive is not None:
            applicable = [exclusive]

        unit_price = base_price
        applied_ids = []
        if override is None:
            for rule in applicable:
                if rule["action"] == "fixed_price":
                    unit_price = rule["value"]
                elif rule["action"] == "amount_adjustment":
                    unit_price += rule["value"]
                else:
                    unit_price *= Decimal("1") + rule["value"] / Decimal("100")
                if unit_price < 0:
                    raise InventoryError("Price rules cannot produce a negative unit price.")
                applied_ids.append(rule["rule_id"])
        else:
            unit_price = override
        unit_price = unit_price.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        subtotal = (unit_price * amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        record = _freeze({"quote_id": quote_key, "item_id": item_key,
                          "item_name": self._items[item_key], "quantity": format(amount, "f"),
                          "quote_date": day.isoformat(), "base_unit_price": format(base_price, ".4f"),
                          "unit_price": format(unit_price, ".4f"),
                          "line_subtotal": format(subtotal, ".2f"),
                          "applied_rule_ids": tuple(applied_ids),
                          "conditions": conditions,
                          "manual_override": override is not None,
                          "override_actor": actor})
        self._price_quotes[quote_key] = {"_fingerprint": fingerprint, "record": record}
        return record

    def set_item_vendor(self, item_id, vendor_id, *, vendor_sku=None, unit_cost,
                        preferred=False, minimum_order_quantity=None, lead_time_days=0):
        item_key = _identifier(item_id, "Item ID")
        vendor_key = _identifier(vendor_id, "Vendor ID")
        if item_key not in self._items:
            raise InventoryError("Item was not found.")
        if vendor_sku is not None and (not isinstance(vendor_sku, str) or not vendor_sku.strip()):
            raise InventoryError("Vendor SKU must be nonempty when supplied.")
        if not isinstance(preferred, bool):
            raise InventoryError("Preferred vendor flag must be a boolean.")
        if isinstance(lead_time_days, bool) or not isinstance(lead_time_days, int) or lead_time_days < 0:
            raise InventoryError("Vendor lead time must be a nonnegative integer.")
        cost = _decimal(unit_cost, "Vendor unit cost", positive=True)
        minimum = (_decimal(minimum_order_quantity, "Minimum order quantity", positive=True)
                   if minimum_order_quantity is not None else None)
        suppliers = self._item_vendors.setdefault(item_key, {})
        if preferred:
            for supplier in suppliers.values():
                supplier["preferred"] = False
        supplier = {"item_id": item_key, "vendor_id": vendor_key,
                    "vendor_sku": vendor_sku.strip() if vendor_sku is not None else None,
                    "unit_cost": cost, "preferred": preferred,
                    "minimum_order_quantity": minimum, "lead_time_days": lead_time_days}
        suppliers[vendor_key] = supplier
        return _freeze({**supplier, "unit_cost": format(cost, "f"),
                        "minimum_order_quantity": format(minimum, "f") if minimum is not None else None})

    def item_vendors(self, item_id):
        item_key = _identifier(item_id, "Item ID")
        if item_key not in self._items:
            raise InventoryError("Item was not found.")
        rows = self._item_vendors.get(item_key, {}).values()
        return tuple(_freeze({**row, "unit_cost": format(row["unit_cost"], "f"),
                              "minimum_order_quantity": (format(row["minimum_order_quantity"], "f")
                                                         if row["minimum_order_quantity"] is not None else None)})
                     for row in sorted(rows, key=lambda entry: entry["vendor_id"]))

    def set_reorder_policy(self, item_id, *, reorder_point, target_quantity):
        item_key = _identifier(item_id, "Item ID")
        if item_key not in self._items:
            raise InventoryError("Item was not found.")
        point = _decimal(reorder_point, "Reorder point")
        target = _decimal(target_quantity, "Target quantity", positive=True)
        if target <= point:
            raise InventoryError("Target quantity must exceed the reorder point.")
        self._reorder_policies[item_key] = {"reorder_point": point, "target_quantity": target}
        return MappingProxyType({"item_id": item_key, "reorder_point": format(point, "f"),
                                 "target_quantity": format(target, "f")})

    def reorder_suggestions(self, on_order=None):
        if on_order is None:
            on_order = {}
        if not isinstance(on_order, dict):
            raise InventoryError("On-order quantities must be supplied as an item mapping.")
        normalized_on_order = {}
        for item_id, quantity in on_order.items():
            item_key = _identifier(item_id, "Item ID")
            if item_key not in self._items:
                raise InventoryError("On-order quantities contain an unknown item.")
            normalized_on_order[item_key] = _decimal(quantity, "On-order quantity")
        suggestions = []
        for item_key, policy in sorted(self._reorder_policies.items()):
            available = self._on_hand[item_key] + normalized_on_order.get(item_key, Decimal("0"))
            if available >= policy["reorder_point"]:
                continue
            quantity = policy["target_quantity"] - available
            suppliers = self._item_vendors.get(item_key, {})
            preferred = next((row for row in suppliers.values() if row["preferred"]), None)
            if preferred is None:
                raise InventoryError(f"Item {item_key} is below its reorder point but has no preferred vendor.")
            minimum = preferred["minimum_order_quantity"]
            if minimum is not None:
                quantity = max(quantity, minimum)
            cost = (quantity * preferred["unit_cost"]).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            suggestions.append({"item_id": item_key, "item_name": self._items[item_key],
                                "on_hand_quantity": format(self._on_hand[item_key], "f"),
                                "on_order_quantity": format(normalized_on_order.get(item_key, Decimal("0")), "f"),
                                "available_quantity": format(available, "f"),
                                "reorder_point": format(policy["reorder_point"], "f"),
                                "suggested_quantity": format(quantity, "f"),
                                "vendor_id": preferred["vendor_id"],
                                "vendor_sku": preferred["vendor_sku"],
                                "unit_cost": format(preferred["unit_cost"], "f"),
                                "lead_time_days": preferred["lead_time_days"],
                                "estimated_cost": format(cost, ".2f")})
        return tuple(_freeze(row) for row in suggestions)

    def receive(self, movement_id, item_id, quantity, unit_cost, source_id, *, job_id=None,
                lot_id=None, expires_on=None, occurred_on=None, serial_ids=None):
        prior = self._movements.get(movement_id.strip()) if isinstance(movement_id, str) else None
        if prior is not None:
            try:
                amount = format(_decimal(quantity, "Quantity", positive=True), "f")
                cost = format(_decimal(unit_cost, "Unit cost", positive=True), "f")
                lot = _identifier(lot_id, "Lot ID") if lot_id is not None else None
                expiration = _calendar_date(expires_on, "Expiration date").isoformat() if expires_on is not None else None
                day = _calendar_date(occurred_on, "Movement date").isoformat() if occurred_on is not None else None
                serials = tuple(_identifier(value, "Serial ID") for value in serial_ids) if serial_ids is not None else ()
                candidate = (item_id.strip(), "receipt", amount, cost, source_id.strip(),
                             job_id.strip() if job_id is not None else None, lot, expiration, day, serials)
                existing = (prior["item_id"], prior["kind"], prior["quantity"], prior["unit_cost"],
                            prior["source_id"], prior["job_id"], prior["lot_id"], prior["expires_on"],
                            prior["occurred_on"], tuple(prior["serial_ids"]))
                if candidate == existing:
                    return MappingProxyType(dict(prior))
            except (InventoryError, AttributeError):
                pass
        return self._move(movement_id, item_id, quantity, source_id, "receipt",
                          unit_cost=unit_cost, job_id=job_id, lot_id=lot_id,
                          expires_on=expires_on, occurred_on=occurred_on,
                          serial_ids=serial_ids)

    def issue(self, movement_id, item_id, quantity, source_id, *, job_id=None,
              lot_id=None, occurred_on=None, serial_ids=None):
        return self._move(movement_id, item_id, quantity, source_id, "issue",
                          job_id=job_id, lot_id=lot_id, occurred_on=occurred_on,
                          serial_ids=serial_ids)

    def record_batch(self, movements):
        """Record receipts and issues atomically as one reviewed batch."""
        if not isinstance(movements, (tuple, list)) or not movements:
            raise InventoryError("A nonempty inventory movement batch is required.")
        allowed = {"kind", "movement_id", "item_id", "quantity", "unit_cost", "source_id",
                   "job_id", "lot_id", "expires_on", "occurred_on", "serial_ids"}
        original_on_hand = dict(self._on_hand)
        original_movements = dict(self._movements)
        original_sources = set(self._sources)
        original_lot_quantities = dict(self._lot_quantities)
        original_lot_expirations = dict(self._lot_expirations)
        original_last_movement_date = dict(self._last_movement_date)
        original_serial_registry = dict(self._serial_registry)
        try:
            records = []
            for values in movements:
                if not isinstance(values, dict) or set(values) - allowed:
                    raise InventoryError("Inventory batch movement fields are invalid.")
                kind = values.get("kind")
                if kind == "receipt":
                    records.append(self.receive(values.get("movement_id"), values.get("item_id"),
                                                values.get("quantity"), values.get("unit_cost"),
                                                values.get("source_id"), job_id=values.get("job_id"),
                                                lot_id=values.get("lot_id"),
                                                expires_on=values.get("expires_on"),
                                                occurred_on=values.get("occurred_on"),
                                                serial_ids=values.get("serial_ids")))
                elif kind == "issue":
                    records.append(self.issue(values.get("movement_id"), values.get("item_id"),
                                              values.get("quantity"), values.get("source_id"),
                                              job_id=values.get("job_id"), lot_id=values.get("lot_id"),
                                              occurred_on=values.get("occurred_on"),
                                              serial_ids=values.get("serial_ids")))
                else:
                    raise InventoryError("Inventory movement kind is unsupported.")
        except Exception:
            self._on_hand = original_on_hand
            self._movements = original_movements
            self._sources = original_sources
            self._lot_quantities = original_lot_quantities
            self._lot_expirations = original_lot_expirations
            self._last_movement_date = original_last_movement_date
            self._serial_registry = original_serial_registry
            raise
        return tuple(records)

    def valuation(self):
        """Return the FIFO on-hand valuation and its source movement evidence."""
        layers = {item_id: [] for item_id in self._items}
        source_ids = {item_id: [] for item_id in self._items}
        for row in self._movements.values():
            item_id = row["item_id"]
            quantity = Decimal(row["quantity"])
            source_ids[item_id].append(row["source_id"])
            if row["kind"] == "receipt":
                serials = row.get("serial_ids")
                if serials:
                    layers[item_id].extend([[Decimal("1"), Decimal(row["unit_cost"]),
                                             row.get("lot_id"), serial] for serial in serials])
                else:
                    layers[item_id].append([quantity, Decimal(row["unit_cost"]), row.get("lot_id"), None])
                continue
            remaining = quantity
            while remaining:
                candidates = [layer for layer in layers[item_id]
                              if (row.get("serial_ids") and layer[3] in row["serial_ids"])
                              or (not row.get("serial_ids") and
                                  (row.get("lot_id") is None or layer[2] == row["lot_id"]))]
                if not candidates:
                    raise InventoryError("Inventory cost layers are unavailable.")
                layer = candidates[0]
                consumed = min(remaining, layer[0])
                layer[0] -= consumed
                remaining -= consumed
                if not layer[0]:
                    layers[item_id].remove(layer)
        items = {}
        total_quantity = Decimal("0")
        total_value = Decimal("0")
        for item_id in sorted(self._items):
            quantity = sum((layer[0] for layer in layers[item_id]), Decimal("0"))
            value = sum((layer[0] * layer[1] for layer in layers[item_id]), Decimal("0"))
            total_quantity += quantity
            total_value += value
            items[item_id] = {"name": self._items[item_id],
                              "quantity_on_hand": format(quantity, "f"),
                              "value": format(value, "f"),
                              "source_ids": tuple(source_ids[item_id])}
        return _freeze({"quantity_on_hand": format(total_quantity, "f"),
                        "value": format(total_value, "f"), "items": items})

    def job_summary(self, job_id):
        if not isinstance(job_id, str) or not job_id.strip():
            raise InventoryError("Job ID is required.")
        key = job_id.strip()
        movements = [row for row in self._movements.values() if row.get("job_id") == key]
        if not movements:
            raise InventoryError("Job has no inventory movements.")
        issued = sum((Decimal(row["quantity"]) for row in movements if row["kind"] == "issue"), Decimal("0"))
        receipt_cost = sum((Decimal(row["quantity"]) * Decimal(row["unit_cost"])
                            for row in movements if row["kind"] == "receipt"), Decimal("0"))
        layers = {}
        issued_cost_by_movement = {}
        for row in self._movements.values():
            item_layers = layers.setdefault(row["item_id"], [])
            quantity = Decimal(row["quantity"])
            if row["kind"] == "receipt":
                serials = row.get("serial_ids")
                if serials:
                    item_layers.extend([[Decimal("1"), Decimal(row["unit_cost"]),
                                         row.get("lot_id"), serial] for serial in serials])
                else:
                    item_layers.append([quantity, Decimal(row["unit_cost"]), row.get("lot_id"), None])
                continue
            remaining = quantity
            cost = Decimal("0")
            while remaining:
                candidates = [layer for layer in item_layers
                              if (row.get("serial_ids") and layer[3] in row["serial_ids"])
                              or (not row.get("serial_ids") and
                                  (row.get("lot_id") is None or layer[2] == row["lot_id"]))]
                if not candidates:
                    raise InventoryError("Inventory cost layers are unavailable.")
                layer = candidates[0]
                layer_quantity, layer_cost = layer[0], layer[1]
                consumed = min(remaining, layer_quantity)
                cost += consumed * layer_cost
                layer_quantity -= consumed
                remaining -= consumed
                if layer_quantity:
                    layer[0] = layer_quantity
                else:
                    item_layers.remove(layer)
            issued_cost_by_movement[row["movement_id"]] = cost
        by_item = {}
        for row in movements:
            item = by_item.setdefault(row["item_id"], {"issued_quantity": Decimal("0"),
                                                        "receipt_cost": Decimal("0"),
                                                        "issued_cost": Decimal("0")})
            if row["kind"] == "issue":
                item["issued_quantity"] += Decimal(row["quantity"])
                item["issued_cost"] += issued_cost_by_movement[row["movement_id"]]
            else:
                item["receipt_cost"] += Decimal(row["quantity"]) * Decimal(row["unit_cost"])
        issued_cost = sum((values["issued_cost"] for values in by_item.values()), Decimal("0"))
        return _freeze({"job_id": key, "issued_quantity": format(issued, "f"),
                        "receipt_cost": format(receipt_cost, "f"), "movement_count": len(movements),
                        "issued_cost": format(issued_cost, "f"),
                        "source_ids": tuple(row["source_id"] for row in movements),
                        "items": {item_id: {"issued_quantity": format(values["issued_quantity"], "f"),
                                             "receipt_cost": format(values["receipt_cost"], "f"),
                                             "issued_cost": format(values["issued_cost"], "f")}
                                  for item_id, values in sorted(by_item.items())}})

    def lot_trace(self, item_id, lot_id, *, as_of):
        item_key = _identifier(item_id, "Item ID")
        lot_key = _identifier(lot_id, "Lot ID")
        day = _calendar_date(as_of, "Trace date")
        if item_key not in self._items or not self._lot_tracked[item_key]:
            raise InventoryError("A lot-tracked item is required.")
        key = (item_key, lot_key)
        if key not in self._lot_expirations:
            raise InventoryError("Inventory lot was not found.")
        movements = [row for row in self._movements.values()
                     if row["item_id"] == item_key and row.get("lot_id") == lot_key
                     and row.get("occurred_on") is not None
                     and date.fromisoformat(row["occurred_on"]) <= day]
        expires_on = self._lot_expirations[key]
        received = sum((Decimal(row["quantity"]) for row in movements
                        if row["kind"] == "receipt"), Decimal("0"))
        issued = sum((Decimal(row["quantity"]) for row in movements
                      if row["kind"] == "issue"), Decimal("0"))
        quantity = received - issued
        status = ("not_received" if received == 0 else
                  "depleted" if quantity == 0 else
                  "expired" if expires_on is not None and day > expires_on else "active")
        return _freeze({
            "item_id": item_key, "lot_id": lot_key,
            "expires_on": expires_on.isoformat() if expires_on else None,
            "as_of": day.isoformat(), "status": status,
            "quantity_received": format(received, "f"),
            "quantity_issued": format(issued, "f"),
            "quantity_on_hand": format(quantity, "f"),
            "movement_ids": tuple(row["movement_id"] for row in movements),
            "source_ids": tuple(row["source_id"] for row in movements),
        })

    def serial_trace(self, item_id, serial_id, *, as_of):
        item_key = _identifier(item_id, "Item ID")
        serial_key = _identifier(serial_id, "Serial ID")
        day = _calendar_date(as_of, "Trace date")
        if item_key not in self._items or not self._serial_tracked[item_key]:
            raise InventoryError("A serial-tracked item is required.")
        history = [row for row in self._movements.values()
                   if row["item_id"] == item_key and serial_key in row.get("serial_ids", ())]
        if not history:
            raise InventoryError("Inventory serial was not found.")
        movements = [row for row in history if row.get("occurred_on") is not None
                     and date.fromisoformat(row["occurred_on"]) <= day]
        receipts = [row for row in movements if row["kind"] == "receipt"]
        issues = [row for row in movements if row["kind"] == "issue"]
        received = bool(receipts)
        issued = bool(issues)
        row = receipts[0] if receipts else None
        return _freeze({
            "item_id": item_key, "serial_id": serial_key, "as_of": day.isoformat(),
            "status": "not_received" if not received else "issued" if issued else "on_hand",
            "lot_id": row.get("lot_id") if row else None,
            "expires_on": row.get("expires_on") if row else None,
            "movement_ids": tuple(entry["movement_id"] for entry in movements),
            "source_ids": tuple(entry["source_id"] for entry in movements),
        })

    def start_count(self, count_id, item_id, *, counted_on, lot_id=None):
        """Open an inventory count against a dated, immutable quantity snapshot."""
        key = _identifier(count_id, "Count ID")
        item_key = _identifier(item_id, "Item ID")
        day = _calendar_date(counted_on, "Count date")
        if item_key not in self._items:
            raise InventoryError("Item was not found.")
        lot_key = _identifier(lot_id, "Lot ID") if lot_id is not None else None
        if self._lot_tracked[item_key] != (lot_key is not None):
            raise InventoryError("Lot-tracked counts require exactly one lot ID.")
        if key in self._counts:
            raise InventoryError("Count ID already exists.")
        if any(existing["item_id"] == item_key and existing["lot_id"] == lot_key
               and existing["status"] == "open" for existing in self._counts.values()):
            raise InventoryError("An inventory count is already open for this item and lot.")
        if any(row["item_id"] == item_key and row.get("occurred_on")
               and date.fromisoformat(row["occurred_on"]) > day
               for row in self._movements.values()):
            raise InventoryError("Count date precedes an existing inventory movement.")
        lot_identity = (item_key, lot_key) if lot_key is not None else None
        if lot_key is not None and lot_identity not in self._lot_expirations:
            raise InventoryError("Counted inventory lot was not received for this item.")
        serials = tuple(sorted(serial for (tracked_item, serial), state in self._serial_registry.items()
                               if tracked_item == item_key and state["status"] == "on_hand"
                               and (lot_key is None or state["lot_id"] == lot_key)))
        expected = (Decimal(len(serials)) if self._serial_tracked[item_key] else
                    self._lot_quantities[lot_identity] if lot_identity is not None else
                    self._on_hand[item_key])
        self._counts[key] = {
            "count_id": key, "item_id": item_key, "lot_id": lot_key,
            "counted_on": day.isoformat(), "status": "open",
            "expected_quantity": format(expected, "f"),
            "expected_serial_ids": serials if self._serial_tracked[item_key] else (),
            "snapshot_movement_ids": tuple(sorted(
                movement_id for movement_id, row in self._movements.items()
                if row["item_id"] == item_key)),
        }
        return _freeze(self._counts[key])

    def complete_count(self, count_id, observed_quantity, *, source_id, counted_on,
                       unit_cost=None, observed_serial_ids=None):
        """Finalize a count, post any variance as source-linked inventory movements."""
        key = _identifier(count_id, "Count ID")
        source_key = _identifier(source_id, "Count source ID")
        day = _calendar_date(counted_on, "Count date")
        record = self._counts.get(key)
        if record is None or record["status"] != "open":
            raise InventoryError("An open inventory count is required.")
        if record["counted_on"] != day.isoformat():
            raise InventoryError("Count completion date must match its opening date.")
        item_key, lot_key = record["item_id"], record["lot_id"]
        if any(row["item_id"] == item_key
               and movement_id not in record["snapshot_movement_ids"]
               for movement_id, row in self._movements.items()):
            raise InventoryError("Inventory changed after the count opened; start a new count.")
        if source_key in self._count_sources or source_key in self._sources:
            raise InventoryError("Count source ID already exists.")
        observed = _decimal(observed_quantity, "Observed quantity")
        serial_tracked = self._serial_tracked[item_key]
        if serial_tracked:
            if not isinstance(observed_serial_ids, (tuple, list)):
                raise InventoryError("Serial-tracked counts require the observed serial IDs.")
            observed_serials = tuple(_identifier(serial, "Serial ID") for serial in observed_serial_ids)
            if len(set(observed_serials)) != len(observed_serials) or observed != Decimal(len(observed_serials)):
                raise InventoryError("Observed serial IDs must be unique and match the observed whole-unit quantity.")
        else:
            if observed_serial_ids is not None:
                raise InventoryError("Observed serial IDs require a serial-tracked item.")
            observed_serials = ()
        expected = Decimal(record["expected_quantity"])
        variance = observed - expected
        cost = _decimal(unit_cost, "Count adjustment unit cost", positive=True) if unit_cost is not None else None
        if serial_tracked:
            current_serials = set(record["expected_serial_ids"])
            observed_set = set(observed_serials)
            issued_serials = tuple(sorted(current_serials - observed_set))
            received_serials = tuple(sorted(observed_set - current_serials))
            if received_serials and cost is None:
                raise InventoryError("A positive serial variance requires a unit cost.")
            if not received_serials and cost is not None:
                raise InventoryError("Unit cost applies only when a count adds serial inventory.")
        else:
            issued_serials = received_serials = ()
            if variance > 0 and cost is None:
                raise InventoryError("A positive count variance requires a unit cost.")
        if variance < 0 and not serial_tracked and cost is not None:
            raise InventoryError("Unit cost applies only when a count adds inventory.")
        movement_ids = []
        if serial_tracked:
            movements = []
            if issued_serials:
                movements.append({
                    "kind": "issue", "movement_id": f"{key}-issue", "item_id": item_key,
                    "quantity": str(len(issued_serials)), "source_id": f"{source_key}:issue",
                    "lot_id": lot_key, "occurred_on": day, "serial_ids": issued_serials,
                })
            if received_serials:
                movements.append({
                    "kind": "receipt", "movement_id": f"{key}-receipt", "item_id": item_key,
                    "quantity": str(len(received_serials)), "unit_cost": format(cost, "f"),
                    "source_id": f"{source_key}:receipt", "lot_id": lot_key,
                    "expires_on": (self._lot_expirations[(item_key, lot_key)]
                                   if lot_key is not None else None),
                    "occurred_on": day, "serial_ids": received_serials,
                })
            for movement in self.record_batch(movements) if movements else ():
                movement_ids.append(movement["movement_id"])
        elif variance:
            if variance > 0:
                movement = self.receive(
                    f"{key}-receipt", item_key, format(variance, "f"), format(cost, "f"),
                    f"{source_key}:receipt", lot_id=lot_key,
                    expires_on=(self._lot_expirations[(item_key, lot_key)]
                                if lot_key is not None else None), occurred_on=day)
            else:
                movement = self.issue(
                    f"{key}-issue", item_key, format(abs(variance), "f"),
                    f"{source_key}:issue", lot_id=lot_key, occurred_on=day)
            movement_ids.append(movement["movement_id"])
        record.update({
            "status": "completed", "observed_quantity": format(observed, "f"),
            "variance": format(variance, "f"), "observed_serial_ids": observed_serials,
            "source_id": source_key, "adjustment_movement_ids": tuple(movement_ids),
        })
        self._count_sources.add(source_key)
        return _freeze(record)

    def issue_costs_by_source(self):
        """Return each inventory issue's FIFO cost under its durable source ID."""
        layers = {}
        results = {}
        for row in self._movements.values():
            item_layers = layers.setdefault(row["item_id"], [])
            quantity = Decimal(row["quantity"])
            if row["kind"] == "receipt":
                serials = row.get("serial_ids")
                if serials:
                    item_layers.extend([[Decimal("1"), Decimal(row["unit_cost"]),
                                         row.get("lot_id"), serial] for serial in serials])
                else:
                    item_layers.append([quantity, Decimal(row["unit_cost"]),
                                        row.get("lot_id"), None])
                continue
            remaining, cost = quantity, Decimal("0")
            while remaining:
                candidates = [layer for layer in item_layers
                              if (row.get("serial_ids") and layer[3] in row["serial_ids"])
                              or (not row.get("serial_ids") and
                                  (row.get("lot_id") is None or layer[2] == row["lot_id"]))]
                if not candidates:
                    raise InventoryError("Inventory cost layers are unavailable.")
                layer = candidates[0]
                consumed = min(remaining, layer[0])
                cost += consumed * layer[1]
                layer[0] -= consumed
                remaining -= consumed
                if not layer[0]:
                    item_layers.remove(layer)
            source_id = row["source_id"]
            results[source_id] = {
                "movement_id": row["movement_id"], "item_id": row["item_id"],
                "quantity": row["quantity"], "cost": format(cost, "f"),
                "occurred_on": row.get("occurred_on")}
        return _freeze(results)

    @property
    def issue_relief_claims(self):
        """Return each durable ledger relief claim and the issue sources it binds."""
        return MappingProxyType({claim_id: tuple(claim["source_ids"])
                                 for claim_id, claim in sorted(self._invoice_cogs_claims.items())})

    def validate_invoice_cogs_claim(self, invoice_id, source_ids, request_hash):
        """Check a posting claim without reserving or mutating the inventory book."""
        invoice_key = _identifier(invoice_id, "Invoice ID")
        if (not isinstance(source_ids, (tuple, list)) or not source_ids or
                any(not isinstance(source, str) or not source.strip() for source in source_ids)):
            raise InventoryError("Invoice COGS requires nonempty inventory issue source IDs.")
        normalized_sources = tuple(source.strip() for source in source_ids)
        if len(set(normalized_sources)) != len(normalized_sources):
            raise InventoryError("Invoice COGS issue sources must be unique.")
        if (not isinstance(request_hash, str) or len(request_hash) != 64 or
                any(char not in "0123456789abcdef" for char in request_hash)):
            raise InventoryError("Invoice COGS posting hash is invalid.")
        if self._store is None:
            raise InventoryError("Invoice COGS source claims require durable inventory storage.")
        issue_sources = {row["source_id"] for row in self._movements.values()
                         if row["kind"] == "issue"}
        if not set(normalized_sources) <= issue_sources:
            raise InventoryError("Invoice COGS references an unknown inventory issue source.")
        candidate = {"request_hash": request_hash, "source_ids": normalized_sources}
        existing = self._invoice_cogs_claims.get(invoice_key)
        if existing is not None and existing != candidate:
            raise InventoryError("Invoice COGS is already bound to a different posting.")
        claimed_elsewhere = {source for other_invoice, claim in self._invoice_cogs_claims.items()
                             if other_invoice != invoice_key for source in claim["source_ids"]}
        if claimed_elsewhere.intersection(normalized_sources):
            raise InventoryError("Inventory issue source is already claimed by another invoice.")
        return MappingProxyType({"invoice_id": invoice_key,
                                 "request_hash": request_hash,
                                 "source_ids": normalized_sources})

    def claim_invoice_cogs(self, invoice_id, source_ids, request_hash):
        """Exclusively bind issued FIFO layers to one durable invoice posting."""
        candidate = self.validate_invoice_cogs_claim(invoice_id, source_ids, request_hash)
        invoice_key = candidate["invoice_id"]
        existing = self._invoice_cogs_claims.get(invoice_key)
        if existing is not None:
            return candidate
        self._invoice_cogs_claims[invoice_key] = {
            "request_hash": request_hash, "source_ids": candidate["source_ids"]}
        return candidate

    def _move(self, movement_id, item_id, quantity, source_id, kind, *, unit_cost=None,
              job_id=None, lot_id=None, expires_on=None, occurred_on=None, serial_ids=None):
        values = (movement_id, item_id, source_id)
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise InventoryError("Movement, item, and source IDs are required.")
        movement_key, item_key, source_key = movement_id.strip(), item_id.strip(), source_id.strip()
        if item_key not in self._items or movement_key in self._movements or source_key in self._sources:
            raise InventoryError("Item was not found or movement/source ID already exists.")
        amount = _decimal(quantity, "Quantity", positive=True)
        cost = _decimal(unit_cost, "Unit cost", positive=True) if kind == "receipt" else None
        if job_id is not None and (not isinstance(job_id, str) or not job_id.strip()):
            raise InventoryError("Job ID must be a nonempty string when supplied.")
        tracked = self._lot_tracked[item_key]
        serial_tracked = self._serial_tracked[item_key]
        if serial_ids is None:
            serial_keys = ()
        else:
            if not isinstance(serial_ids, (tuple, list)):
                raise InventoryError("Serial IDs must be supplied as a collection.")
            serial_keys = tuple(_identifier(value, "Serial ID") for value in serial_ids)
            if len(set(serial_keys)) != len(serial_keys):
                raise InventoryError("Serial IDs must be unique within a movement.")
        if serial_tracked:
            if (not serial_keys or amount != amount.to_integral_value()
                    or len(serial_keys) != int(amount) or occurred_on is None):
                raise InventoryError("Serial-tracked movements require a date and one serial per whole unit.")
        elif serial_keys:
            raise InventoryError("Serial IDs require a serial-tracked item.")
        lot_key = _identifier(lot_id, "Lot ID") if lot_id is not None else None
        day = _calendar_date(occurred_on, "Movement date") if occurred_on is not None else None
        expiration = _calendar_date(expires_on, "Expiration date") if expires_on is not None else None
        if tracked and (lot_key is None or day is None):
            raise InventoryError("Lot-tracked movements require a lot ID and movement date.")
        if not tracked and (lot_key is not None or expiration is not None):
            raise InventoryError("Lot details require a lot-tracked item.")
        if kind == "issue" and expiration is not None:
            raise InventoryError("Expiration date is set on a receipt, not an issue.")
        lot_identity = (item_key, lot_key) if lot_key is not None else None
        if (tracked or serial_tracked) and self._last_movement_date.get(item_key) is not None and day < self._last_movement_date[item_key]:
            raise InventoryError("Tracked inventory movement dates must be recorded in chronological order.")
        if kind == "receipt" and tracked:
            if expiration is not None and expiration < day:
                raise InventoryError("A lot cannot be received after its expiration date.")
            if lot_identity in self._lot_expirations and self._lot_expirations[lot_identity] != expiration:
                raise InventoryError("A lot's expiration date cannot change between receipts.")
        if kind == "issue" and tracked:
            if lot_identity not in self._lot_expirations:
                raise InventoryError("Issued lot was not received for this item.")
            expiration = self._lot_expirations[lot_identity]
            if expiration is not None and day > expiration:
                raise InventoryError("Expired inventory lots cannot be issued.")
            if amount > self._lot_quantities.get(lot_identity, Decimal("0")):
                raise InventoryError("Issue exceeds quantity available in the selected lot.")
        if kind == "issue" and amount > self._on_hand[item_key]:
            raise InventoryError("Issue exceeds quantity on hand.")
        if serial_tracked:
            if kind == "receipt" and any((item_key, serial) in self._serial_registry for serial in serial_keys):
                raise InventoryError("A serial ID has already been received for this item.")
            if kind == "issue" and any(
                    (item_key, serial) not in self._serial_registry
                    or self._serial_registry[(item_key, serial)]["status"] != "on_hand"
                    or (lot_key is not None and self._serial_registry[(item_key, serial)]["lot_id"] != lot_key)
                    for serial in serial_keys):
                raise InventoryError("Every issued serial must be on hand in the selected lot.")
        if kind == "receipt" and tracked:
            self._lot_expirations.setdefault(lot_identity, expiration)
            self._lot_quantities[lot_identity] = self._lot_quantities.get(lot_identity, Decimal("0")) + amount
        elif kind == "issue" and tracked:
            self._lot_quantities[lot_identity] -= amount
        if tracked or serial_tracked:
            self._last_movement_date[item_key] = day
        if serial_tracked:
            for serial in serial_keys:
                if kind == "receipt":
                    self._serial_registry[(item_key, serial)] = {
                        "status": "on_hand", "lot_id": lot_key,
                        "expires_on": expiration.isoformat() if expiration else None}
                else:
                    self._serial_registry[(item_key, serial)]["status"] = "issued"
        self._on_hand[item_key] += amount if kind == "receipt" else -amount
        record = {"movement_id": movement_key, "item_id": item_key, "kind": kind,
                  "quantity": format(amount, "f"), "quantity_on_hand": format(self._on_hand[item_key], "f"),
                  "source_id": source_key, "job_id": job_id.strip() if job_id is not None else None,
                  "lot_id": lot_key, "expires_on": expiration.isoformat() if expiration else None,
                  "occurred_on": day.isoformat() if day else None,
                  "serial_ids": serial_keys}
        if kind == "receipt":
            record["unit_cost"] = format(cost, "f")
        self._movements[movement_key] = record
        self._sources.add(source_key)
        return MappingProxyType(dict(record))


def _persist_mutation(method):
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        outer = self._mutation_depth == 0
        self._mutation_depth += 1
        try:
            result = method(self, *args, **kwargs)
            if outer:
                self._save()
            return result
        finally:
            self._mutation_depth -= 1
    return wrapped


for _method_name in ("add_item", "add_category", "assign_category", "assign_tax_code", "add_price_rule",
                     "quote_price", "set_item_vendor", "set_reorder_policy", "receive",
                     "issue", "record_batch", "start_count", "complete_count",
                     "claim_invoice_cogs"):
    setattr(InventoryBook, _method_name,
            _persist_mutation(getattr(InventoryBook, _method_name)))
