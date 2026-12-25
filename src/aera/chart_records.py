"""Account types and cash accounts saved in the company file's records group "chart".

Written from the native book whenever a chart is created or an account changes, and read back by the
UI and reports. Demo companies never use this group: their types come from the labelled demo file.
A company file without this group has no saved types, and reports say so instead of guessing.
"""
from aera import security
from aera.company_records import load_state
from aera.records_store import encode_records

CHART_KEY = "chart"
_CASH_TYPES = ("BANK", "CASH")


def chart_document(native_accounts):
    """native_accounts: the native details account list (dicts with id, name, code, type, parent_id,
    placeholder). The root account is kept as root_id; cash accounts are non-placeholder bank/cash."""
    root = [a for a in native_accounts if a["type"] == "ROOT"]
    if len(root) != 1:
        raise ValueError("A native chart must have exactly one root account.")
    accounts = sorted((a for a in native_accounts if a["type"] != "ROOT"), key=lambda a: a["id"])
    return {
        "root_id": root[0]["id"],
        "accounts": [{"account_id": a["id"], "name": a["name"], "code": a["code"],
                      "account_type": a["type"], "parent_id": a["parent_id"],
                      "placeholder": bool(a["placeholder"])} for a in accounts],
        "cash_accounts": sorted(a["id"] for a in accounts
                                if a["type"] in _CASH_TYPES and not a["placeholder"]),
    }


def save_chart(store, native_accounts):
    security.permit(store.path, "accounts")
    state = load_state(store)
    state[CHART_KEY] = chart_document(native_accounts)
    store.save_records(encode_records(state))


def read_chart(store):
    """None when the company file has no saved chart; otherwise the chart document."""
    return load_state(store).get(CHART_KEY)


def chart_types_and_names(chart):
    """(types, names, cash accounts) for the report and chart screens. Empty when no chart is saved."""
    if chart is None:
        return {}, {}, []
    types = {a["account_id"]: a["account_type"] for a in chart["accounts"]}
    names = {a["account_id"]: a["name"] for a in chart["accounts"]}
    return types, names, list(chart["cash_accounts"])
