"""Scoped source-backed inventory quantities, costs, and job links."""
from decimal import Decimal, InvalidOperation
from types import MappingProxyType


class InventoryError(ValueError):
    pass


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


def _freeze(value):
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    return value


class InventoryBook:
    def __init__(self):
        self._items = {}
        self._movements = {}
        self._sources = set()
        self._on_hand = {}

    @property
    def items(self):
        return tuple(MappingProxyType({"item_id": key, "name": self._items[key],
                                       "quantity_on_hand": format(self._on_hand[key], "f")})
                     for key in sorted(self._items))

    @property
    def movements(self):
        return tuple(MappingProxyType(dict(self._movements[key]))
                     for key in sorted(self._movements))

    def add_item(self, item_id, name):
        if not all(isinstance(value, str) and value.strip() for value in (item_id, name)):
            raise InventoryError("Item ID and name are required.")
        key = item_id.strip()
        if key in self._items:
            raise InventoryError("Item ID already exists.")
        self._items[key] = name.strip()
        self._on_hand[key] = Decimal("0")
        return MappingProxyType({"item_id": key, "name": self._items[key]})

    def receive(self, movement_id, item_id, quantity, unit_cost, source_id, *, job_id=None):
        return self._move(movement_id, item_id, quantity, source_id, "receipt", unit_cost=unit_cost, job_id=job_id)

    def issue(self, movement_id, item_id, quantity, source_id, *, job_id=None):
        return self._move(movement_id, item_id, quantity, source_id, "issue", job_id=job_id)

    def record_batch(self, movements):
        """Record receipts and issues atomically as one reviewed batch."""
        if not isinstance(movements, (tuple, list)) or not movements:
            raise InventoryError("A nonempty inventory movement batch is required.")
        allowed = {"kind", "movement_id", "item_id", "quantity", "unit_cost", "source_id", "job_id"}
        original_on_hand = dict(self._on_hand)
        original_movements = dict(self._movements)
        original_sources = set(self._sources)
        try:
            records = []
            for values in movements:
                if not isinstance(values, dict) or set(values) - allowed:
                    raise InventoryError("Inventory batch movement fields are invalid.")
                kind = values.get("kind")
                if kind == "receipt":
                    records.append(self.receive(values.get("movement_id"), values.get("item_id"),
                                                values.get("quantity"), values.get("unit_cost"),
                                                values.get("source_id"), job_id=values.get("job_id")))
                elif kind == "issue":
                    records.append(self.issue(values.get("movement_id"), values.get("item_id"),
                                              values.get("quantity"), values.get("source_id"),
                                              job_id=values.get("job_id")))
                else:
                    raise InventoryError("Inventory movement kind is unsupported.")
        except Exception:
            self._on_hand = original_on_hand
            self._movements = original_movements
            self._sources = original_sources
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
                layers[item_id].append([quantity, Decimal(row["unit_cost"])])
                continue
            remaining = quantity
            while remaining:
                if not layers[item_id]:
                    raise InventoryError("Inventory cost layers are unavailable.")
                layer = layers[item_id][0]
                consumed = min(remaining, layer[0])
                layer[0] -= consumed
                remaining -= consumed
                if not layer[0]:
                    layers[item_id].pop(0)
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
                item_layers.append([quantity, Decimal(row["unit_cost"])])
                continue
            remaining = quantity
            cost = Decimal("0")
            while remaining:
                if not item_layers:
                    raise InventoryError("Inventory cost layers are unavailable.")
                layer_quantity, layer_cost = item_layers[0]
                consumed = min(remaining, layer_quantity)
                cost += consumed * layer_cost
                layer_quantity -= consumed
                remaining -= consumed
                if layer_quantity:
                    item_layers[0][0] = layer_quantity
                else:
                    item_layers.pop(0)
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

    def _move(self, movement_id, item_id, quantity, source_id, kind, *, unit_cost=None, job_id=None):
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
        if kind == "issue" and amount > self._on_hand[item_key]:
            raise InventoryError("Issue exceeds quantity on hand.")
        self._on_hand[item_key] += amount if kind == "receipt" else -amount
        record = {"movement_id": movement_key, "item_id": item_key, "kind": kind,
                  "quantity": format(amount, "f"), "quantity_on_hand": format(self._on_hand[item_key], "f"),
                  "source_id": source_key, "job_id": job_id.strip() if job_id is not None else None}
        if kind == "receipt":
            record["unit_cost"] = format(cost, "f")
        self._movements[movement_key] = record
        self._sources.add(source_key)
        return MappingProxyType(dict(record))
