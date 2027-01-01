"""Actions an AI may propose. Nothing is done until a person approves it.

Proposals are saved in the company file (records group "ai_proposals") as pending. approve() runs the
same service call a person would use, under that person's permissions. No Qt here."""
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation

from aera import amounts
from aera.company_records import load_state, update_group
from aera.storage import CompanyStore
from aera.ui import entry_service, services

GROUP = "ai_proposals"
ACTIONS = {
    "record_transaction": ("Post money in or out", ("date", "description", "account", "other_account",
                                                    "direction", "amount")),
    "add_customer_or_vendor": ("Add a customer or vendor", ("kind", "name", "email")),
    "create_invoice_or_bill": ("Create an invoice (AR) or bill (AP)", ("kind", "party", "amount", "date")),
    "categorise_bank_line": ("Categorise an imported bank line", ("line_id", "account")),
}
_OPTIONAL = {"email"}


class ActionError(ValueError):
    pass


def _accounts(workspace):
    _types, names, _cash = services.company_types(workspace)
    return {name.lower(): identity for identity, name in names.items()}


def _account(workspace, name):
    found = _accounts(workspace).get(str(name).strip().lower())
    if found is None:
        raise ActionError(f"There is no account called {name!r}.")
    return found


def _party(workspace, kind, name):
    wanted = "customer" if kind == "AR" else "vendor"
    for party in services.list_parties(workspace):
        if party["kind"] == wanted and party["name"].lower() == str(name).strip().lower():
            return party["id"]
    raise ActionError(f"There is no {wanted} called {name!r}.")


def _amount(value):
    try:
        number = Decimal(amounts.plain(value))
    except InvalidOperation:
        raise ActionError(f"{value!r} is not an amount.") from None
    if not number.is_finite() or number <= 0 or number != number.quantize(Decimal("0.01")):
        raise ActionError("The amount must be more than zero with at most two decimals.")
    return str(number)


def clean(workspace, action, params):
    """Checked parameters for one action, or ActionError naming what is wrong."""
    if action not in ACTIONS:
        raise ActionError(f"Unknown action {action!r}.")
    if not isinstance(params, dict):
        raise ActionError("Parameters must be an object.")
    fields = ACTIONS[action][1]
    unknown = sorted(set(params) - set(fields))
    if unknown:
        raise ActionError(f"Unknown parameters: {', '.join(unknown)}.")
    values = {f: str(params.get(f, "")).strip() for f in fields}
    missing = [f for f in fields if not values[f] and f not in _OPTIONAL]
    if missing:
        raise ActionError(f"Missing: {', '.join(missing)}.")
    if "date" in values:
        try:
            values["date"] = date.fromisoformat(values["date"]).isoformat()
        except ValueError:
            raise ActionError("The date must be YYYY-MM-DD.") from None
    if "amount" in values:
        values["amount"] = _amount(values["amount"])
    if action == "record_transaction":
        if values["direction"] not in ("in", "out"):
            raise ActionError("direction must be in or out.")
        if _account(workspace, values["account"]) == _account(workspace, values["other_account"]):
            raise ActionError("The two accounts must differ.")
    elif action == "add_customer_or_vendor" and values["kind"] not in ("customer", "vendor"):
        raise ActionError("kind must be customer or vendor.")
    elif action == "create_invoice_or_bill":
        if values["kind"] not in ("AR", "AP"):
            raise ActionError("kind must be AR or AP.")
        _party(workspace, values["kind"], values["party"])
    elif action == "categorise_bank_line":
        _account(workspace, values["account"])
    return values


def describe(action, params):
    title = ACTIONS.get(action, (action,))[0]
    return f"{title}: " + ", ".join(f"{k} {v}" for k, v in params.items() if v)


def proposals(workspace):
    if workspace is None:
        return []
    return list(load_state(CompanyStore(workspace.path)).get(GROUP) or [])


def submit(workspace, items, source):
    """Save proposals as pending. items: [{"action", "params", "reason"}]. All or nothing."""
    if workspace is None:
        raise ActionError("No company is open.")
    if not isinstance(items, list) or not items or len(items) > 100:
        raise ActionError("Provide a list of 1 to 100 actions.")
    made = []
    for item in items:
        if not isinstance(item, dict):
            raise ActionError("Each action must be an object.")
        made.append({"id": uuid.uuid4().hex, "action": item.get("action"),
                     "params": clean(workspace, item.get("action"), item.get("params")),
                     "reason": str(item.get("reason", ""))[:500], "source": str(source)[:80],
                     "status": "pending", "result": "",
                     "proposed_at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    update_group(CompanyStore(workspace.path), GROUP, list, lambda current: (list(current) + made, None))
    return made


def _set(workspace, identity, expected, status, result=""):
    """Move one proposal from expected to status, or refuse (so it cannot run twice)."""
    def mutate(current):
        rows = [dict(r) for r in current]
        for row in rows:
            if row["id"] == identity:
                if row["status"] != expected:
                    raise ActionError(f"This proposal is already {row['status']}.")
                row.update(status=status, result=result)
                return rows, dict(row)
        raise ActionError("That proposal no longer exists.")

    return update_group(CompanyStore(workspace.path), GROUP, list, mutate)


def reject(workspace, identity):
    _permit(workspace, "records")
    return _set(workspace, identity, "pending", "rejected")


def _permit(workspace, action):
    services.require(workspace, action)


def _run(workspace, action, p):
    if action == "record_transaction":
        _permit(workspace, "post")
        command = entry_service.new_register_command(
            workspace, _account(workspace, p["account"]), _account(workspace, p["other_account"]), p["date"],
            p["description"], Decimal(p["amount"]) if p["direction"] == "in" else None,
            Decimal(p["amount"]) if p["direction"] == "out" else None)
        entry_service.post_command(workspace, command)
        return "Posted."
    _permit(workspace, "records")
    if action == "add_customer_or_vendor":
        services.save_party(workspace, {"kind": p["kind"], "name": p["name"], "email": p["email"]})
        return "Added."
    if action == "create_invoice_or_bill":
        services.create_document(workspace, p["kind"], _party(workspace, p["kind"], p["party"]), p["amount"],
                                 p["date"])
        return "Created."
    services.bank_categorise(workspace, p["line_id"], _account(workspace, p["account"]))
    return "Categorised."


def approve(workspace, identity):
    """Carry out one pending proposal. Refusals mark it failed with the reason."""
    _permit(workspace, "records")
    row = _set(workspace, identity, "pending", "running")
    try:
        result = _run(workspace, row["action"], clean(workspace, row["action"], row["params"]))
    except (ValueError, PermissionError) as error:
        return _set(workspace, identity, "running", "failed", str(error))
    return _set(workspace, identity, "running", "done", result)


def context(workspace):
    """What an AI is told: account, customer, vendor and unmatched bank line names. No tax numbers."""
    book = services.banking_state(workspace)["book"] or {"lines": []}
    return {
        "actions": {key: {"does": text, "params": list(fields)} for key, (text, fields) in ACTIONS.items()},
        "accounts": sorted(services.company_types(workspace)[1].values()),
        "parties": [{"kind": p["kind"], "name": p["name"]} for p in services.list_parties(workspace)],
        "uncategorised_bank_lines": [
            {"line_id": l["provider_id"], "date": l["date"], "description": l["description"], "amount": l["amount"]}
            for l in book["lines"] if not l.get("category_account_id")],
        "today": date.today().isoformat(),
    }


PROMPT = ('You help with bookkeeping. Propose actions only; a person approves each one. Use only the listed '
          'actions, accounts and names. Reply with JSON: {"items": [{"action": ..., "params": {...}, '
          '"reason": ...}]}. Reply {"items": []} if nothing fits.')


def ask(workspace, request, llm):
    """Ask a model for proposals. Invalid ones are dropped and counted. Returns (saved, dropped)."""
    if not str(request).strip():
        raise ActionError("Say what you want done.")
    reply = llm(PROMPT, [dict(context(workspace), request=str(request))])
    if reply is None:
        raise ActionError("The AI did not answer. Check that the local model server is running.")
    good, dropped = [], 0
    for item in reply[:100]:
        try:
            clean(workspace, item.get("action"), item.get("params"))
            good.append(item)
        except (ValueError, AttributeError):
            dropped += 1
    return (submit(workspace, good, "local AI") if good else []), dropped
