"""Inventory rows to costed results, without Qt. The calculation is aera.inventory."""
from aera import inventory
from aera.company_records import load_state, update_group
from aera.storage import CompanyStore

ITEM_FIELDS = ("item_id", "name", "unit")
MOVE_FIELDS = ("movement_id", "item_id", "on", "kind", "quantity", "unit_cost", "note")
RESULT_HEADERS = ("Method", "Cost of goods sold", "Ending inventory")


def records(item_rows, movement_rows):
    """Checked item and movement objects. Raises ValueError naming the bad row."""
    items = [inventory.item_from_dict(r) for r in item_rows]
    movements = [inventory.movement_from_dict(dict(r, unit_cost=r["unit_cost"] or None)) for r in movement_rows]
    return items, movements


def _dicts(rows, fields):
    out = []
    for row in rows:
        values = [str(v).strip() for v in row][:len(fields)] + [""] * (len(fields) - len(row))
        if any(values):
            out.append(dict(zip(fields, values)))
    return out


def _records_from(tables):
    return records(_dicts(tables.get("items", []), ITEM_FIELDS), _dicts(tables.get("movements", []), MOVE_FIELDS))


def tables(workspace, make):
    saved = load_state(CompanyStore(workspace.path)).get("inventory") or {}
    return [make(name, title, fields, [[r.get(f) for f in fields] for r in saved.get(name, [])], True)
            for name, title, fields in (("items", "Items", ITEM_FIELDS), ("movements", "Movements", MOVE_FIELDS))]


def save_records(workspace, items, movements):
    data = {"items": [i.as_dict() for i in items], "movements": [m.as_dict() for m in movements]}
    update_group(CompanyStore(workspace.path), "inventory", dict, lambda _current: (data, data))


def save(workspace, table_data):
    save_records(workspace, *_records_from(table_data))


def cost(items, movements):
    """(method, cost of goods sold, ending inventory) for each method."""
    try:
        flows = [inventory.cost_flow(items, movements, method) for method in inventory.METHODS]
    except inventory.InventoryIncomplete as error:
        raise ValueError(f"{error} " + " ".join(i["message"] for i in error.issues[:3])) from None
    return [(f.method, f.as_dict()["totals"]["cost_of_goods_sold"]["value"],
             f.as_dict()["totals"]["ending"]["value"]) for f in flows]


def calculate(table_data):
    return cost(*_records_from(table_data))
