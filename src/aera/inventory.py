"""Inventory quantities and cost flow (FIFO, LIFO, moving weighted average).

This is an application-level calculator only. It never posts to the ledger:
it returns figures (cost of goods sold, ending inventory value) that a user
reviews and then posts, if they choose, through the normal journal boundary.

Quantities and unit costs are exact decimal text held as Fractions. Floats
and booleans are refused. Values are rounded to cents (half up) only when a
result is rendered, never during the calculation.

Costing runs only when the records are complete: every movement names a known
item, every inbound movement has a unit cost, no movement id repeats and stock
never goes below zero. Otherwise InventoryIncomplete lists what to fix.
"""
from dataclasses import dataclass, field
from datetime import date
from fractions import Fraction
from math import floor

from .money_text import money, parse_money

KINDS = ("purchase", "sale", "adjustment_in", "adjustment_out")
INBOUND = frozenset({"purchase", "adjustment_in"})
OUTBOUND = frozenset({"sale", "adjustment_out"})
METHODS = ("fifo", "lifo", "weighted_average")


class InventoryIncomplete(ValueError):
    """Raised when costing is asked for but the records have issues."""

    def __init__(self, issues):
        self.issues = list(issues)
        super().__init__(f"Inventory records are incomplete ({len(self.issues)} issue(s)); "
                         "fix them before costing.")


# ----- exact numbers ---------------------------------------------------------
def _terminates(value):
    denominator = value.denominator
    for prime in (2, 5):
        while denominator % prime == 0:
            denominator //= prime
    return denominator == 1


def _exact(raw, label):
    try:
        value = parse_money(raw)
    except ValueError as error:
        raise ValueError(f"{label} must be an exact decimal string.") from error
    if not _terminates(value):
        raise ValueError(f"{label} must be an exact decimal string.")
    return value


def decimal_text(value):
    """Plain decimal text for a terminating Fraction, e.g. "2.5" or "-3"."""
    value = Fraction(value)
    if not _terminates(value):
        raise ValueError("Value is not a terminating decimal.")
    sign = "-" if value < 0 else ""
    value = abs(value)
    places = 0
    while (value * 10 ** places).denominator != 1:
        places += 1
    digits = str((value * 10 ** places).numerator).rjust(places + 1, "0")
    if places == 0:
        return sign + digits
    return f"{sign}{digits[:-places]}.{digits[-places:]}"


def round_cents(value):
    """Round an exact value to cents, half away from zero (ROUND_HALF_UP)."""
    value = Fraction(value)
    sign = -1 if value < 0 else 1
    cents = floor(abs(value) * 100 + Fraction(1, 2))
    return sign * Fraction(cents, 100)


def _money_text(value):
    return money(round_cents(value))


def _check_date(on, label):
    if type(on) is not date:
        raise ValueError(f"{label} must be a calendar date.")


# ----- records ---------------------------------------------------------------
@dataclass(frozen=True)
class InventoryItem:
    item_id: str
    name: str
    unit: str = "each"

    def __post_init__(self):
        for label, value in (("Item id", self.item_id), ("Item name", self.name), ("Unit", self.unit)):
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{label} must be non-empty text.")

    def as_dict(self):
        return {"item_id": self.item_id, "name": self.name, "unit": self.unit}


def item_from_dict(record):
    """Build an InventoryItem from a stored JSON record."""
    if not isinstance(record, dict):
        raise ValueError("An inventory item record must be an object.")
    return InventoryItem(record.get("item_id"), record.get("name"), record.get("unit", "each"))


@dataclass(frozen=True)
class Movement:
    movement_id: str
    item_id: str
    on: date
    kind: str
    quantity: Fraction
    unit_cost: Fraction | None = None
    note: str = ""

    def __post_init__(self):
        if not isinstance(self.movement_id, str) or not self.movement_id.strip():
            raise ValueError("Movement id must be non-empty text.")
        if not isinstance(self.item_id, str) or not self.item_id.strip():
            raise ValueError("Movement item id must be non-empty text.")
        _check_date(self.on, "Movement date")
        if self.kind not in KINDS:
            raise ValueError("Movement kind must be purchase, sale, adjustment_in or adjustment_out.")
        quantity = _exact(self.quantity, "Quantity")
        if quantity <= 0:
            raise ValueError("Quantity must be greater than zero.")
        object.__setattr__(self, "quantity", quantity)
        if self.unit_cost is not None:
            if self.kind in OUTBOUND:
                raise ValueError(f"A {self.kind} takes its cost from the costing method; "
                                 "do not give a unit cost.")
            unit_cost = _exact(self.unit_cost, "Unit cost")
            if unit_cost < 0:
                raise ValueError("Unit cost cannot be negative.")
            object.__setattr__(self, "unit_cost", unit_cost)
        if not isinstance(self.note, str):
            raise ValueError("Movement note must be text.")

    @property
    def inbound(self):
        return self.kind in INBOUND

    def as_dict(self):
        return {"movement_id": self.movement_id, "item_id": self.item_id, "on": self.on.isoformat(),
                "kind": self.kind, "quantity": decimal_text(self.quantity),
                "unit_cost": None if self.unit_cost is None else decimal_text(self.unit_cost),
                "note": self.note}


def movement_from_dict(record):
    """Build a Movement from a stored JSON record (date as YYYY-MM-DD)."""
    if not isinstance(record, dict):
        raise ValueError("An inventory movement record must be an object.")
    raw_on = record.get("on")
    if not isinstance(raw_on, str):
        raise ValueError("Movement date must be YYYY-MM-DD text.")
    try:
        on = date.fromisoformat(raw_on)
    except ValueError as error:
        raise ValueError("Movement date must be YYYY-MM-DD text.") from error
    return Movement(record.get("movement_id"), record.get("item_id"), on, record.get("kind"),
                    record.get("quantity"), record.get("unit_cost"), record.get("note", ""))


def _ordered(movements):
    """Date order; inbound before outbound on the same date; then movement id."""
    return sorted(movements, key=lambda m: (m.on, 0 if m.inbound else 1, m.movement_id))


def _issue(code, message, item_id=None, movement_id=None):
    return {"code": code, "item_id": item_id, "movement_id": movement_id, "message": message}


# ----- completeness ----------------------------------------------------------
def completeness(items, movements):
    """List what stops costing. An empty list means the records are complete."""
    issues = []
    known = {}
    for item in items:
        if item.item_id in known:
            issues.append(_issue("duplicate_item", f"Item {item.item_id} is listed more than once.",
                                 item.item_id))
        known.setdefault(item.item_id, item)
    seen = set()
    for movement in movements:
        if movement.movement_id in seen:
            issues.append(_issue("duplicate_movement",
                                 f"Movement id {movement.movement_id} is used more than once.",
                                 movement.item_id, movement.movement_id))
        seen.add(movement.movement_id)
        if movement.item_id not in known:
            issues.append(_issue("unknown_item",
                                 f"Movement {movement.movement_id} names item {movement.item_id}, "
                                 "which is not in the item list.", movement.item_id, movement.movement_id))
        if movement.inbound and movement.unit_cost is None:
            issues.append(_issue("missing_unit_cost",
                                 f"The {movement.kind} {movement.movement_id} on "
                                 f"{movement.on.isoformat()} has no unit cost.",
                                 movement.item_id, movement.movement_id))
    on_hand = {}
    for movement in _ordered(movements):
        if movement.item_id not in known:
            continue
        quantity = on_hand.get(movement.item_id, Fraction(0))
        quantity += movement.quantity if movement.inbound else -movement.quantity
        on_hand[movement.item_id] = quantity
        if quantity < 0:
            issues.append(_issue("negative_quantity",
                                 f"The {movement.kind} {movement.movement_id} on "
                                 f"{movement.on.isoformat()} takes {decimal_text(movement.quantity)} "
                                 f"of item {movement.item_id}, leaving {decimal_text(quantity)} on hand.",
                                 movement.item_id, movement.movement_id))
    return issues


# ----- costing state ---------------------------------------------------------
@dataclass
class Layer:
    """Units still on hand from one inbound movement, at its unit cost."""
    movement_id: str
    on: date
    quantity: Fraction
    unit_cost: Fraction

    @property
    def value(self):
        return self.quantity * self.unit_cost

    def as_dict(self):
        return {"movement_id": self.movement_id, "on": self.on.isoformat(),
                "quantity": decimal_text(self.quantity), "unit_cost": decimal_text(self.unit_cost),
                "value": _money_text(self.value)}


class _Stock:
    def __init__(self, method):
        self.method = method
        self.layers = []
        self.quantity = Fraction(0)
        self.value = Fraction(0)

    def receive(self, movement):
        self.quantity += movement.quantity
        self.value += movement.quantity * movement.unit_cost
        if self.method != "weighted_average":
            self.layers.append(Layer(movement.movement_id, movement.on, movement.quantity,
                                     movement.unit_cost))

    def issue(self, quantity):
        """Remove quantity and return its exact cost."""
        if self.method == "weighted_average":
            cost = self.value * quantity / self.quantity
        else:
            cost, remaining = Fraction(0), quantity
            while remaining:
                layer = self.layers[0] if self.method == "fifo" else self.layers[-1]
                taken = min(remaining, layer.quantity)
                cost += taken * layer.unit_cost
                layer.quantity -= taken
                remaining -= taken
                if not layer.quantity:
                    self.layers.remove(layer)
        self.quantity -= quantity
        self.value -= cost
        return cost


# ----- results ---------------------------------------------------------------
FIGURES = ("opening", "purchases", "adjustments_in", "cost_of_goods_sold", "ending")


@dataclass
class ItemFlow:
    """One item's movement in quantity and value over the period."""
    item_id: str
    name: str
    unit: str
    quantities: dict = field(default_factory=lambda: {k: Fraction(0) for k in FIGURES})
    values: dict = field(default_factory=lambda: {k: Fraction(0) for k in FIGURES})
    layers: list = field(default_factory=list)

    def as_dict(self):
        return {"item_id": self.item_id, "name": self.name, "unit": self.unit,
                **{name: {"quantity": decimal_text(self.quantities[name]),
                          "value": _money_text(self.values[name])} for name in FIGURES},
                "layers": [layer.as_dict() for layer in self.layers]}


@dataclass
class CostFlow:
    """Cost-flow result for every item and in total. Figures are exact."""
    method: str
    start: date | None
    end: date | None
    items: list
    totals: dict
    total_quantities: dict

    @property
    def cost_of_goods_sold(self):
        return self.totals["cost_of_goods_sold"]

    @property
    def ending_value(self):
        return self.totals["ending"]

    def as_dict(self):
        return {"method": self.method,
                "period": {"start": self.start.isoformat() if self.start else None,
                           "end": self.end.isoformat() if self.end else None},
                "items": [flow.as_dict() for flow in self.items],
                "totals": {name: {"quantity": decimal_text(self.total_quantities[name]),
                                  "value": _money_text(self.totals[name])} for name in FIGURES},
                "posting": "Not posted. Review these figures and post through the journal."}


def _check_period(start, end):
    if start is not None:
        _check_date(start, "Start")
    if end is not None:
        _check_date(end, "End")
    if start is not None and end is not None and end < start:
        raise ValueError("End date must be on or after the start date.")


def cost_flow(items, movements, method, start=None, end=None):
    """Cost of goods sold and ending inventory for an inclusive period.

    Movements before ``start`` build the opening balance; movements after
    ``end`` are ignored. Without ``start`` the opening balance is zero.
    """
    if method not in METHODS:
        raise ValueError("Costing method must be fifo, lifo or weighted_average.")
    _check_period(start, end)
    items, movements = list(items), list(movements)
    issues = completeness(items, movements)
    if issues:
        raise InventoryIncomplete(issues)
    flows = {item.item_id: ItemFlow(item.item_id, item.name, item.unit) for item in items}
    stocks = {item.item_id: _Stock(method) for item in items}
    opened = start is None
    for movement in _ordered(movements):
        if end is not None and movement.on > end:
            break
        if not opened and movement.on >= start:
            _snapshot(flows, stocks, "opening")
            opened = True
        stock, flow = stocks[movement.item_id], flows[movement.item_id]
        if movement.inbound:
            stock.receive(movement)
            cost = movement.quantity * movement.unit_cost
            figure = "purchases" if movement.kind == "purchase" else "adjustments_in"
        else:
            cost = stock.issue(movement.quantity)
            figure = "cost_of_goods_sold"
        if opened:
            flow.quantities[figure] += movement.quantity
            flow.values[figure] += cost
    if not opened:
        _snapshot(flows, stocks, "opening")
    _snapshot(flows, stocks, "ending")
    for item_id, flow in flows.items():
        flow.layers = [Layer(l.movement_id, l.on, l.quantity, l.unit_cost) for l in stocks[item_id].layers]
    ordered = [flows[item.item_id] for item in items]
    totals = {name: sum((f.values[name] for f in ordered), Fraction(0)) for name in FIGURES}
    quantities = {name: sum((f.quantities[name] for f in ordered), Fraction(0)) for name in FIGURES}
    return CostFlow(method, start, end, ordered, totals, quantities)


def _snapshot(flows, stocks, figure):
    for item_id, flow in flows.items():
        flow.quantities[figure] = stocks[item_id].quantity
        flow.values[figure] = stocks[item_id].value


@dataclass
class MethodComparison:
    """The same records costed by every method, side by side."""
    results: dict

    def as_dict(self):
        first = next(iter(self.results.values()))
        return {"period": {"start": first.start.isoformat() if first.start else None,
                           "end": first.end.isoformat() if first.end else None},
                "methods": {method: {"cost_of_goods_sold": _money_text(r.cost_of_goods_sold),
                                     "ending_inventory": _money_text(r.ending_value)}
                            for method, r in self.results.items()},
                "items": {flow.item_id: {method: {
                    "cost_of_goods_sold": _money_text(r.items[i].values["cost_of_goods_sold"]),
                    "ending_inventory": _money_text(r.items[i].values["ending"])}
                    for method, r in self.results.items()} for i, flow in enumerate(first.items)},
                "posting": "Not posted. Review these figures and post through the journal."}


def compare_methods(items, movements, start=None, end=None):
    """COGS and ending inventory under FIFO, LIFO and weighted average."""
    items, movements = list(items), list(movements)
    return MethodComparison({method: cost_flow(items, movements, method, start, end)
                             for method in METHODS})
