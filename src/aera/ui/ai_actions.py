"""Actions an AI may propose. Nothing is done until a person approves it.

Proposals are saved in the company file (records group "ai_proposals") as pending. approve() runs the
same service call a person would use, under that person's permissions. No Qt here.

Every proposal keeps the source, reason and optional model confidence.  Deterministic validation
runs before a proposal is saved and again before approval, so a fabricated account, unknown party,
malformed amount or unbalanced journal is refused.
"""
import math
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation

from aera.company_records import load_state, update_group
from aera.storage import CompanyStore
from aera.ui import entry_service, services

GROUP = "ai_proposals"
ACTIONS = {
    "record_transaction": ("Post money in or out", ("date", "description", "account", "other_account",
                                                    "direction", "amount")),
    "post_journal": ("Post a balanced journal entry", ("date", "description", "splits")),
    "add_customer_or_vendor": ("Add a customer or vendor", ("kind", "name", "email")),
    "create_invoice_or_bill": ("Create an invoice (AR) or bill (AP)", ("kind", "party", "amount", "date")),
    "categorise_bank_line": ("Categorise an imported bank line", ("line_id", "account")),
    "categorise_bank_lines": ("Categorise several imported bank lines", ("lines",)),
}
_OPTIONAL = {"email"}
STRING_FIELDS = ("date", "description", "account", "other_account", "direction", "amount", "kind", "name",
                 "email", "party", "line_id")


class ActionError(ValueError):
    pass


def _accounts(workspace):
    _types, names, _cash = services.company_types(workspace)
    return {name.lower(): identity for identity, name in names.items()}


def _account(workspace, name):
    if not isinstance(name, str) or not name.strip():
        raise ActionError("Each account must be a non-empty account name.")
    found = _accounts(workspace).get(name.strip().lower())
    if found is None:
        raise ActionError(f"There is no account called {name!r}.")
    return found


def _party(workspace, kind, name):
    wanted = "customer" if kind == "AR" else "vendor"
    for party in services.list_parties(workspace):
        if party["kind"] == wanted and party["name"].lower() == str(name).strip().lower():
            return party["id"]
    raise ActionError(f"There is no {wanted} called {name!r}.")


def _decimal(value, label, *, allow_zero=False):
    if isinstance(value, bool):
        raise ActionError(f"{label} must be a number, not true or false.")
    try:
        number = Decimal(str(value).replace(",", "").strip())
    except InvalidOperation:
        raise ActionError(f"{value!r} is not an amount.") from None
    if not number.is_finite():
        raise ActionError(f"{label} must be a finite amount.")
    if number != number.quantize(Decimal("0.01")):
        raise ActionError(f"{label} must have at most two decimals.")
    if abs(number) > Decimal("1000000000000"):
        raise ActionError(f"{label} is too large.")
    if number < 0 or (number == 0 and not allow_zero):
        raise ActionError(f"{label} must be {'zero or more' if allow_zero else 'more than zero'}.")
    return number


def _amount(value):
    return str(_decimal(value, "The amount"))


def _journal_amount(value):
    if isinstance(value, bool):
        raise ActionError("A split amount must be a number, not true or false.")
    try:
        raw = Decimal(str(value).replace(",", "").strip())
    except InvalidOperation:
        raise ActionError(f"{value!r} is not a split amount.") from None
    if not raw.is_finite():
        raise ActionError("A split amount must be a finite number.")
    if raw == 0:
        raise ActionError("A split amount cannot be zero.")
    if abs(raw) > Decimal("1000000000000"):
        raise ActionError("A split amount is too large.")
    if raw != raw.quantize(Decimal("0.01")):
        raise ActionError("Each split amount must have at most two decimals.")
    return format(raw, ".2f")


def _text(value, name, *, limit=500, required=True):
    text = str(value).strip() if value is not None else ""
    if required and not text:
        raise ActionError(f"Missing: {name}.")
    if len(text) > limit:
        raise ActionError(f"{name} must be at most {limit} characters.")
    return text


def _clean_journal(params, workspace=None):
    date_text = _iso_date(params.get("date"))
    description = _text(params.get("description"), "description", limit=1000)
    splits_in = params.get("splits")
    if not isinstance(splits_in, list) or not 2 <= len(splits_in) <= 100:
        raise ActionError("splits must be a list of 2 to 100 journal lines.")
    splits = []
    total = Decimal("0")
    for number, item in enumerate(splits_in, 1):
        if not isinstance(item, dict):
            raise ActionError(f"Split {number} must be an object with account, amount and optional memo.")
        unknown_fields = sorted(set(item) - {"account", "amount", "memo"})
        if unknown_fields:
            raise ActionError(f"Split {number} has unknown fields: {', '.join(unknown_fields)}.")
        account = _text(item.get("account"), f"splits[{number}].account", limit=200)
        if workspace is not None:
            _account(workspace, account)
        if "amount" not in item or str(item.get("amount", "")).strip() == "":
            raise ActionError(f"Missing: splits[{number}].amount.")
        amount = _journal_amount(item.get("amount"))
        memo = _text(item.get("memo", ""), f"splits[{number}].memo", limit=200, required=False)
        total += Decimal(amount)
        splits.append({"account": account, "amount": amount, "memo": memo})
    if total != 0:
        raise ActionError(f"The journal does not balance: total is {total:.2f}. Nothing was proposed.")
    return {"date": date_text, "description": description, "splits": splits}


def _clean_bank_lines(params, workspace=None):
    lines_in = params.get("lines")
    if not isinstance(lines_in, list) or not 1 <= len(lines_in) <= 100:
        raise ActionError("lines must be a list of 1 to 100 bank-line choices.")
    lines = []
    for number, item in enumerate(lines_in, 1):
        if not isinstance(item, dict):
            raise ActionError(f"Line {number} must be an object with line_id and account.")
        unknown_fields = sorted(set(item) - {"line_id", "account", "confidence"})
        if unknown_fields:
            raise ActionError(f"Line {number} has unknown fields: {', '.join(unknown_fields)}.")
        line_id = _text(item.get("line_id"), f"lines[{number}].line_id", limit=200)
        account = _text(item.get("account"), f"lines[{number}].account", limit=200)
        if workspace is not None:
            _account(workspace, account)
        confidence = item.get("confidence")
        if confidence is not None:
            try:
                confidence = float(confidence)
            except (TypeError, ValueError):
                raise ActionError(f"lines[{number}].confidence must be a number from 0 to 1.") from None
            if not math.isfinite(confidence) or not 0.0 <= confidence <= 1.0:
                raise ActionError(f"lines[{number}].confidence must be a number from 0 to 1.")
        lines.append({"line_id": line_id, "account": account,
                      **({"confidence": confidence} if confidence is not None else {})})
    return {"lines": lines}


def _iso_date(value):
    try:
        return date.fromisoformat(str(value).strip()).isoformat()
    except ValueError:
        raise ActionError("The date must be YYYY-MM-DD.") from None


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

    if action == "post_journal":
        return _clean_journal(params, workspace)
    if action == "categorise_bank_lines":
        return _clean_bank_lines(params, workspace)

    values = {f: str(params.get(f, "")).strip() for f in fields}
    missing = [f for f in fields if not values[f] and f not in _OPTIONAL]
    if missing:
        raise ActionError(f"Missing: {', '.join(missing)}.")
    if "date" in values:
        values["date"] = _iso_date(values["date"])
    if "amount" in values:
        values["amount"] = _amount(values["amount"])
    if action == "record_transaction":
        if values["direction"] not in ("in", "out"):
            raise ActionError("direction must be in or out.")
        if _account(workspace, values["account"]) == _account(workspace, values["other_account"]):
            raise ActionError("The two accounts must differ.")
    elif action == "add_customer_or_vendor":
        if values["kind"] not in ("customer", "vendor"):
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
    if action in ("post_journal", "categorise_bank_lines"):
        if action == "post_journal":
            detail = f"{params.get('date')} {params.get('description')}: " + "; ".join(
                f"{s.get('account')} {s.get('amount')}" for s in params.get("splits", []))
        else:
            detail = "; ".join(f"{s.get('line_id')} -> {s.get('account')}" for s in params.get("lines", []))
        return f"{title}: {detail}"
    return f"{title}: " + ", ".join(f"{k} {v}" for k, v in params.items() if v)


def proposals(workspace):
    if workspace is None:
        return []
    return list(load_state(CompanyStore(workspace.path)).get(GROUP) or [])


def _confidence(value):
    if value is None:
        return None
    if isinstance(value, bool):
        raise ActionError("confidence must be a number from 0 to 1.")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ActionError("confidence must be a number from 0 to 1.") from None
    if not math.isfinite(number) or not 0.0 <= number <= 1.0:
        raise ActionError("confidence must be a number from 0 to 1.")
    return round(number, 4)


def submit(workspace, items, source):
    """Save proposals as pending. items: [{"action", "params", "reason", optional "confidence"}]. All or nothing."""
    if workspace is None:
        raise ActionError("No company is open.")
    if not isinstance(items, list) or not items or len(items) > 100:
        raise ActionError("Provide a list of 1 to 100 actions.")
    made = []
    for item in items:
        if not isinstance(item, dict):
            raise ActionError("Each action must be an object.")
        allowed_item_keys = {"action", "params", "reason", "confidence"}
        extra = sorted(set(item) - allowed_item_keys)
        if extra:
            raise ActionError(f"Unknown proposal fields: {', '.join(extra)}.")
        params = clean(workspace, item.get("action"), item.get("params"))
        confidence = _confidence(item.get("confidence"))
        row = {"id": uuid.uuid4().hex, "action": item.get("action"), "params": params,
               "reason": str(item.get("reason", ""))[:500], "source": str(source)[:80],
               "status": "pending", "result": "",
               "proposed_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        if confidence is not None:
            row["confidence"] = confidence
        made.append(row)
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


def _validate_bank_lines(workspace, lines):
    """Check every line and account before applying any categorisation, so nothing is partial."""
    from aera import bank_review, list_status
    store = CompanyStore(workspace.path)
    book = bank_review.read_book(store)
    if book is None:
        raise ActionError("There are no imported bank lines to categorise.")
    _types, names, _cash = services.company_types(workspace)
    closed = set(list_status.inactive(store, "accounts"))
    seen = set()
    for line in lines:
        line_id = line["line_id"]
        if line_id in seen:
            raise ActionError(f"Bank line {line_id!r} appears more than once in this proposal.")
        seen.add(line_id)
        item = next((row for row in book.lines if row.provider_id == line_id), None)
        if item is None:
            raise ActionError(f"There is no saved bank line {line_id!r}.")
        if item.status not in ("unmatched", "categorised"):
            raise ActionError(f"Bank line {line_id!r} is {item.status} and cannot be categorised.")
        account_id = _account(workspace, line["account"])
        if account_id in closed:
            raise ActionError(
                f"{names.get(account_id, line['account'])} is inactive. Choose another account or make it active.")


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
    if action == "post_journal":
        _permit(workspace, "post")
        lines = [(_account(workspace, s["account"]), Decimal(s["amount"]), s.get("memo", ""))
                 for s in p["splits"]]
        command = entry_service.new_split_command(workspace, p["date"], p["description"], lines)
        entry_service.post_command(workspace, command)
        return "Journal posted."
    if action == "add_customer_or_vendor":
        services.save_party(workspace, {"kind": p["kind"], "name": p["name"], "email": p["email"]})
        return "Added."
    if action == "create_invoice_or_bill":
        services.create_document(workspace, p["kind"], _party(workspace, p["kind"], p["party"]), p["amount"],
                                 p["date"])
        return "Created."
    if action == "categorise_bank_lines":
        _validate_bank_lines(workspace, p["lines"])
        for line in p["lines"]:
            services.bank_categorise(workspace, line["line_id"], _account(workspace, line["account"]))
        return f"Categorised {len(p['lines'])} line(s)."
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
    state = services.banking_state(workspace)
    book = state["book"] or {"lines": []}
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
          '"reason": ..., "confidence": 0.0-1.0}]}. Reply {"items": []} if nothing fits. Never invent '
          'accounts, parties, amounts or balances; ask in the reason when information is missing.')


def _reply_items(reply):
    if isinstance(reply, dict):
        items = reply.get("items")
        return items if isinstance(items, list) else []
    if isinstance(reply, list):
        return reply
    return []


def ask(workspace, request, llm):
    """Ask a model for proposals. Invalid ones are dropped and counted. Returns (saved, dropped)."""
    if not str(request).strip():
        raise ActionError("Say what you want done.")
    reply = llm(PROMPT, [dict(context(workspace), request=str(request))])
    if reply is None:
        raise ActionError("The AI did not answer. Check that the local model server is running.")
    good, dropped = [], 0
    for item in _reply_items(reply)[:100]:
        if not isinstance(item, dict):
            dropped += 1
            continue
        try:
            clean(workspace, item.get("action"), item.get("params"))
            _confidence(item.get("confidence"))
            good.append(item)
        except (ValueError, TypeError, AttributeError):
            dropped += 1
    return (submit(workspace, good, "local AI") if good else []), dropped
