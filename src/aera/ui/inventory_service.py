"""Inventory rows to costed results and ledger postings, without Qt.

The calculation is aera.inventory (the nonposting estimate). Posting and reconciliation are
aera.inventory_posting; this module only reads and writes the company file for the screens.
"""
from aera import inventory, inventory_posting, security
from aera.company_records import load_state, update_group
from aera.storage import CompanyStore

ITEM_FIELDS = ("item_id", "name", "unit")
MOVE_FIELDS = ("movement_id", "item_id", "on", "kind", "quantity", "unit_cost", "note")
RESULT_HEADERS = ("Method", "Cost of goods sold", "Ending inventory")
POSTING_HEADERS = ("Movement", "Item", "Kind", "Status", "Ledger transaction", "Inventory change", "COGS", "Revenue",
                   "Voided on", "Void transaction")


def _store(workspace):
    return CompanyStore(workspace.path)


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
    saved = load_state(_store(workspace)).get("inventory") or {}
    return [make(name, title, fields, [[r.get(f) for f in fields] for r in saved.get(name, [])], True)
            for name, title, fields in (("items", "Items", ITEM_FIELDS), ("movements", "Movements", MOVE_FIELDS))]


def save_records(workspace, items, movements):
    """Save items and movements. Other saved inventory keys (accounts, method, links) are kept.

    Once movements are posted, the posted records, their items and the order before them are locked.
    """
    security.permit(workspace.path, "records")
    data = {"items": [i.as_dict() for i in items], "movements": [m.as_dict() for m in movements]}
    store = _store(workspace)

    def mutate(present):
        base = dict(present) if isinstance(present, dict) else {}
        inventory_posting.check_records_change(base, data["items"], data["movements"])
        updated = dict(base)
        updated["items"] = data["items"]
        updated["movements"] = data["movements"]
        return updated, updated

    return update_group(store, "inventory", dict, mutate)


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


# ----- posting helpers used by the screens -----------------------------------
def saved_accounts(workspace):
    return inventory_posting.saved_accounts(_store(workspace))


def account_choices(workspace):
    """Native accounts that may be assigned to a posting role; [] when no engine is open."""
    return inventory_posting.available_accounts(workspace.service, workspace.path)


def account_suggestions(workspace):
    """role -> account_id (or '') for prefilling the picker."""
    return inventory_posting.suggest_accounts(workspace.service, workspace.path, saved_accounts(workspace))


def save_accounts(workspace, mapping):
    security.permit(workspace.path, "records")
    return inventory_posting.save_accounts(workspace.service, workspace.path, mapping)


def saved_method(workspace):
    return inventory_posting.read_method(_store(workspace))


def save_method(workspace, method):
    security.permit(workspace.path, "records")
    return inventory_posting.save_method(workspace.path, method)


def post_movement(workspace, movement_id, *, unit_price=None, settlement=None, actor=inventory_posting.ACTOR):
    return inventory_posting.post_movement(workspace.service, workspace.path, movement_id,
                                           unit_price=unit_price, settlement=settlement, actor=actor)


def void_movement(workspace, movement_id, *, void_on, reason, actor=inventory_posting.ACTOR):
    security.permit(workspace.path, "post")
    return inventory_posting.void_movement(workspace.service, workspace.path, movement_id,
                                           void_on=void_on, reason=reason, actor=actor)


def posting_rows(workspace):
    return inventory_posting.posting_rows(_store(workspace))


def item_ledger(workspace):
    return inventory_posting.item_ledger(_store(workspace))


def reconcile(workspace):
    return inventory_posting.reconcile(_store(workspace))
