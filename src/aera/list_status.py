"""Which accounts, customers and vendors are inactive, and which accounts import with reversed signs.

Record group "list_status":
{"accounts": {id: closing date or ""}, "parties": {id: ""}, "reverse_import": {account id: true or false}}.
Inactive entries keep their history and names. They are left out of every list a person picks from, and new
entries that name one are refused.
"""
from aera import list_history, security
from aera.company_records import load_state, update_group

KINDS = ("accounts", "parties")


def inactive(store, kind):
    return dict(load_state(store).get("list_status", {}).get(kind, {}))


def set_inactive(store, kind, identity, on=""):
    if kind not in KINDS or not identity:
        raise ValueError("Choose the account or contact first.")
    security.permit(store.path, "accounts" if kind == "accounts" else "records")
    update_group(store, "list_status", dict,
                 lambda saved: ({**saved, kind: {**saved.get(kind, {}), identity: on or ""}}, None))
    _note(store, kind, identity, "marked inactive")


def set_active(store, kind, identity):
    if kind not in KINDS:
        raise ValueError("Choose the account or contact first.")
    security.permit(store.path, "accounts" if kind == "accounts" else "records")
    update_group(store, "list_status", dict, lambda saved: (
        {**saved, kind: {k: v for k, v in saved.get(kind, {}).items() if k != identity}}, None))
    _note(store, kind, identity, "marked active")


def _note(store, kind, identity, text):
    """Kept in the history of list changes. Accounts are named in the ledger's own log."""
    if kind == "parties":
        name = next((p["name"] for p in load_state(store).get("parties", []) if p["id"] == identity), identity)
        update_group(store, list_history.GROUP, list, lambda saved: (
            list_history.extended(saved, store.path, "contact", [(name, text)]), None))


def reversed_import(store, account_id):
    """True or False when a choice is remembered for this account, otherwise None."""
    return load_state(store).get("list_status", {}).get("reverse_import", {}).get(account_id)


def remember_reversed_import(store, account_id, value):
    security.permit(store.path, "records")
    update_group(store, "list_status", dict, lambda saved: (
        {**saved, "reverse_import": {**saved.get("reverse_import", {}), account_id: bool(value)}}, None))
