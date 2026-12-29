"""Payroll journal account set-up: saved role-to-account mapping, type checks, and auto-create.

Roles come from aera.payroll_roles. The mapping is saved in the records group "payroll_accounts".
"""
import uuid

from aera import security
from aera.chart_records import read_chart
from aera.company_records import load_state, update_group
from aera.payroll_roles import PAYROLL_ROLES, ROLE_KEYS, PayrollRole, role_by_key  # noqa: F401
from aera.storage import CompanyStore

GROUP = "payroll_accounts"
_NAMESPACE = uuid.UUID("0b8f3c52-6a1e-4d7b-8e2a-5c9d1f4a7b30")
DEMO_PREFIX = "[DEMO] "


class PayrollAccountError(ValueError):
    pass


def _store(path_or_store):
    return path_or_store if isinstance(path_or_store, CompanyStore) else CompanyStore(path_or_store)


def read_mapping(store):
    """{"roles": {key: {"account_id", ...}}, "history": [...]}. Empty when no mapping is saved."""
    group = load_state(store).get(GROUP) or {}
    return {"roles": dict(group.get("roles", {})), "history": list(group.get("history", []))}


def _chart_account(store, account_id):
    chart = read_chart(store)
    if chart is None:
        return None
    for account in chart["accounts"]:
        if account["account_id"] == account_id:
            return account
    return None


def _save(store, mutate):
    def change(group):
        group = dict(group or {"roles": {}, "history": []})
        group["roles"] = dict(group.get("roles", {}))
        group["history"] = list(group.get("history", []))
        mutate(group)
        return group, None
    update_group(store, GROUP, dict, change)


def set_role(store, key, account_id, *, actor, reason=""):
    """Map a payroll role to an existing account of the right type. Changing an existing mapping needs a
    reason and is recorded in the history. Future postings use the new mapping; past ones are unchanged."""
    store = _store(store)
    security.permit(store.path, "payroll")
    role = role_by_key(key)
    if not isinstance(account_id, str) or not account_id:
        raise PayrollAccountError(f"{role.label}: choose an account.")
    account = _chart_account(store, account_id)
    if account is None:
        raise PayrollAccountError(f"{role.label}: that account is not in this company.")
    if account["account_type"] not in role.allowed_types:
        raise PayrollAccountError(
            f"{role.label} needs an account of type {' or '.join(role.allowed_types)}; "
            f"'{account['name']}' is {account['account_type']}. Nothing was saved.")
    current = read_mapping(store)["roles"].get(key)
    if current and current["account_id"] == account_id:
        return
    if current and not reason.strip():
        raise PayrollAccountError(f"Changing the account for {role.label} needs a reason. Nothing was saved.")

    def mutate(group):
        group["roles"][key] = {"account_id": account_id}
        group["history"].append({"role": key, "from": current["account_id"] if current else None,
                                 "to": account_id, "reason": reason.strip(), "actor": actor})
    _save(store, mutate)


def clear_role(store, key, *, actor, reason=""):
    store = _store(store)
    security.permit(store.path, "payroll")
    role = role_by_key(key)
    current = read_mapping(store)["roles"].get(key)
    if current is None:
        return
    if not reason.strip():
        raise PayrollAccountError(f"Clearing the account for {role.label} needs a reason. Nothing was saved.")

    def mutate(group):
        group["roles"].pop(key, None)
        group["history"].append({"role": key, "from": current["account_id"], "to": None,
                                 "reason": reason.strip(), "actor": actor})
    _save(store, mutate)


def partial_accounts(store):
    """Mapped roles only: {role key: account id}."""
    return {k: v["account_id"] for k, v in read_mapping(_store(store))["roles"].items()}


DEMO_POSTING_REFUSAL = ("Demo payroll accounts are [DEMO] records, not GnuCash accounts. A demo pay run cannot be "
                        "posted to the native book. Nothing was posted.")


def refuse_demo_mapping(store):
    """Raise PayrollAccountError when any payroll role is mapped to a demo record. Checked before any native call."""
    if any(v.get("demo") for v in read_mapping(_store(store))["roles"].values()):
        raise PayrollAccountError(DEMO_POSTING_REFUSAL)


def posting_accounts(store):
    """Every role's account id. Raises PayrollAccountError naming each unset role; posting is then refused."""
    refuse_demo_mapping(store)
    mapping = partial_accounts(store)
    missing = [role for role in PAYROLL_ROLES if role.required and role.key not in mapping]
    if missing:
        raise PayrollAccountError("missing journal accounts: " + ", ".join(r.label for r in missing)
                                  + ". Set them up before posting.")
    return mapping


def create_missing_accounts(service, path, *, actor, demo=False):
    """Create an account for each role that has no mapping yet, and map it. Existing accounts are never
    renamed or replaced; a default name already used in the chart gets " (Aera)" appended. Idempotent: a
    mapped role is skipped, and a repeated native command returns the same account. Returns the new
    (role key, account id) pairs. Demo companies get labelled [DEMO] entries in the records only; they
    are not native accounts."""
    store = _store(path)
    security.permit(store.path, "payroll")
    if demo:
        created = []
        for role in PAYROLL_ROLES:
            if role.key in read_mapping(store)["roles"]:
                continue
            account_id = uuid.uuid5(_NAMESPACE, f"demo|{role.key}").hex
            name = DEMO_PREFIX + role.default_name

            def mutate(group, role=role, account_id=account_id, name=name):
                group["roles"][role.key] = {"account_id": account_id, "name": name,
                                            "account_type": role.create_type, "demo": True}
                group["history"].append({"role": role.key, "from": None, "to": account_id,
                                         "reason": "demo set-up", "actor": actor})
            _save(store, mutate)
            created.append((role.key, account_id))
        return created
    company_id = store.read().metadata["company_id"]
    created = []
    for role in PAYROLL_ROLES:
        if role.key in read_mapping(store)["roles"]:
            continue
        chart = read_chart(store)
        names = {a["name"] for a in chart["accounts"]}
        name = role.default_name if role.default_name not in names else role.default_name + " (Aera)"
        command_id = str(uuid.uuid5(_NAMESPACE, f"{company_id}|account|{role.key}"))
        receipt = service.create_account(
            path, command_id=command_id, name=name, account_type=role.create_type, parent_id=chart["root_id"],
            expected_generation=store.read().generation, actor=actor, approved=True)
        account_id = receipt.native_transaction_id  # the account create receipt carries the account id

        def mutate(group, role=role, account_id=account_id):
            group["roles"][role.key] = {"account_id": account_id}
            group["history"].append({"role": role.key, "from": None, "to": account_id,
                                     "reason": "created by payroll account set-up", "actor": actor})
        _save(store, mutate)
        created.append((role.key, account_id))
    return created
