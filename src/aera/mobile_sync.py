"""Two-way sync between Aera and the Aera Mobile app through a JSON sync file.

Aera stays the only authoritative ledger. A sync file is a snapshot of accounts and all
transactions at one revision ("export"). The phone edits accounts/transactions and returns a
file whose ``base_revision`` is the revision it was derived from. Import compares three
states per transaction: the stored base snapshot, the current desktop snapshot and the
returned file. Only changes made on one side are applied. When both sides changed the same
transaction differently, the import is refused and nothing is written.

Pack format (shared with the Android app, format id ``aera.mobile-sync/v1``)::

    {
      "format": "aera.mobile-sync/v1",
      "company": {"name": "...", "currency": "USD"},
      "revision": "<token for this snapshot>",
      "base_revision": "<revision this pack was derived from; empty for a desktop export>",
      "exported_at": "<ISO 8601 UTC>",
      "accounts": [{"id", "name", "type", "parent_id", "placeholder"}],
      "transactions": [{"id", "date", "number", "description",
                        "splits": [{"account_id", "amount", "memo"}]}],
      "deleted_transactions": ["id", ...],
      "invoices": [{"id", "number", "party_id", "party_name", "date", "due_date",
                    "status", "total", "balance"}],
      "bills": [same shape as invoices],
      "payroll": [{"id", "period_end", "year", "employee_count", "gross", "net",
                   "employee_taxes", "employer_taxes"}]
    }

Split amounts are exact decimal strings in ledger sign (debit positive, credit negative)
and must add up to exactly 0.00. ``number`` is informational: Aera's edit and post commands
do not set a transaction number, so a number typed on the phone is not stored.

``invoices``, ``bills`` and ``payroll`` are read-only display data from saved records. They are
optional in a pack (an older export or phone file has none and is treated as empty lists). They
are stored in the base snapshot and must come back unchanged: any difference (including a
missing section when the base had rows) refuses the whole import with a MobileSyncError.
Older snapshots that have only accounts and transactions still load with empty read-only lists.

Changes are applied through the same service calls as the desktop screens:
``CompanyService.post`` (through ``post_and_record``), ``edit_transaction`` and
``delete_transaction``. Those calls still refuse linked-document postings, reconciled
splits and closed periods. Aera has no transaction boundary across several service calls,
so a refusal part-way through a multi-change import can leave the earlier changes applied;
the error says how many were applied and asks for a new export. Re-importing the same file
after a successful import changes nothing.
"""
import json
import re
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from uuid import uuid4

from aera.company_records import load_state, update_group
from aera.models import PostingCommand, SplitInput
from aera.postings import post_and_record, read_postings

FORMAT = "aera.mobile-sync/v1"
GROUP = "mobile_sync"
ACTOR = "aera-desktop-mobile-sync"
REASON = "Changed on the mobile app"
CENT = Decimal("0.01")
_AMOUNT = re.compile(r"^-?(?:0|[1-9][0-9]*)\.[0-9]{2}$")
_TOP_REQUIRED = {"format", "company", "revision", "base_revision", "exported_at", "accounts", "transactions"}
_TOP_ALLOWED = _TOP_REQUIRED | {"deleted_transactions", "invoices", "bills", "payroll"}
_ACCOUNT_FIELDS = ("id", "name", "type", "parent_id", "placeholder")
_TXN_FIELDS = ("id", "date", "number", "description", "splits")
_SPLIT_FIELDS = ("account_id", "amount", "memo")
_READ_ONLY = ("invoices", "bills", "payroll")
_DOC_FIELDS = ("id", "number", "party_id", "party_name", "date", "due_date", "status", "total", "balance")
_PAYROLL_FIELDS = ("id", "period_end", "year", "employee_count", "gross", "net",
                   "employee_taxes", "employer_taxes")
MAX_REVISIONS = 5


class MobileSyncError(ValueError):
    """Refused with a reason. Import refusals raise this or its subclass MobileSyncConflict."""


class MobileSyncConflict(MobileSyncError):
    """Both sides changed the same data differently. Nothing was written. ``conflicts`` lists them."""

    def __init__(self, conflicts):
        self.conflicts = tuple(dict(item) for item in conflicts)
        listed = "; ".join(f"{c['id']}: {c['reason']}" for c in self.conflicts[:5])
        more = f" (+{len(self.conflicts) - 5} more)" if len(self.conflicts) > 5 else ""
        super().__init__(f"Sync stopped because both sides changed the same data: {listed}{more}. "
                         "Nothing was changed.")


def _text(value, label, limit, required=True):
    if not isinstance(value, str):
        raise MobileSyncError(f"{label} must be text.")
    if required and not value.strip():
        raise MobileSyncError(f"{label} is required.")
    if len(value) > limit:
        raise MobileSyncError(f"{label} must be at most {limit} characters.")
    return value


def _date(value, label):
    if not isinstance(value, str) or len(value) != 10:
        raise MobileSyncError(f"{label} must be an ISO date (YYYY-MM-DD).")
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        raise MobileSyncError(f"{label} must be an ISO date (YYYY-MM-DD).") from None
    if parsed.isoformat() != value:
        raise MobileSyncError(f"{label} must be an ISO date (YYYY-MM-DD).")
    return value


def money(value, label="Amount"):
    """Exact Decimal quantized to cents from a Decimal, int, or decimal string. Refuses fractions of a cent."""
    if isinstance(value, bool):
        raise MobileSyncError(f"{label} is not a money value.")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise MobileSyncError(f"{label} is not a money value.") from None
    if not number.is_finite():
        raise MobileSyncError(f"{label} is not a money value.")
    quantized = number.quantize(CENT)
    if quantized != number:
        raise MobileSyncError(f"{label} must have at most two decimal places.")
    return quantized


def _amount_text(value, label="Amount"):
    if not isinstance(value, str) or not _AMOUNT.match(value):
        raise MobileSyncError(f"{label} must be a decimal string with two places, for example -12.34.")
    cents = money(value, label)
    if value.startswith("-") and cents == 0:
        raise MobileSyncError(f"{label} must not be negative zero.")
    return f"{cents:.2f}"


def _validate_accounts(raw):
    if not isinstance(raw, list):
        raise MobileSyncError("Accounts must be a list.")
    accounts, seen = [], set()
    for index, item in enumerate(raw):
        label = f"Account {index + 1}"
        if not isinstance(item, dict) or set(item) != set(_ACCOUNT_FIELDS):
            raise MobileSyncError(f"{label} has missing or unknown fields.")
        account_id = _text(item["id"], f"{label} id", 64, required=True)
        if account_id in seen:
            raise MobileSyncError(f"Account id {account_id!r} appears more than once.")
        seen.add(account_id)
        accounts.append({
            "id": account_id,
            "name": _text(item["name"], f"{label} name", 200, required=True),
            "type": _text(item["type"], f"{label} type", 40, required=True),
            "parent_id": _text(item["parent_id"], f"{label} parent id", 64, required=False),
            "placeholder": item["placeholder"],
        })
        if type(accounts[-1]["placeholder"]) is not bool:
            raise MobileSyncError(f"{label} placeholder must be true or false.")
    return accounts


def _validate_transactions(raw, account_ids):
    if not isinstance(raw, list):
        raise MobileSyncError("Transactions must be a list.")
    transactions, seen = [], set()
    for index, item in enumerate(raw):
        label = f"Transaction {index + 1}"
        if not isinstance(item, dict) or set(item) != set(_TXN_FIELDS):
            raise MobileSyncError(f"{label} has missing or unknown fields.")
        txn_id = _text(item["id"], f"{label} id", 64, required=True)
        if txn_id in seen:
            raise MobileSyncError(f"Transaction id {txn_id!r} appears more than once.")
        seen.add(txn_id)
        splits_raw = item["splits"]
        if not isinstance(splits_raw, list) or len(splits_raw) < 2:
            raise MobileSyncError(f"{label} needs at least two splits.")
        splits, total = [], Decimal("0.00")
        for number, split in enumerate(splits_raw, start=1):
            if not isinstance(split, dict) or set(split) != set(_SPLIT_FIELDS):
                raise MobileSyncError(f"{label} split {number} has missing or unknown fields.")
            account_id = _text(split["account_id"], f"{label} split {number} account", 64, required=True)
            if account_id not in account_ids:
                raise MobileSyncError(f"{label} split {number} uses account {account_id!r}, which is not in the sync file.")
            amount = _amount_text(split["amount"], f"{label} split {number} amount")
            total += Decimal(amount)
            splits.append({"account_id": account_id, "amount": amount,
                           "memo": _text(split["memo"], f"{label} split {number} memo", 500, required=False)})
        if total != 0:
            raise MobileSyncError(f"{label} splits add up to {total:.2f}; they must add up to 0.00.")
        transactions.append({
            "id": txn_id,
            "date": _date(item["date"], f"{label} date"),
            "number": _text(item["number"], f"{label} number", 50, required=False),
            "description": _text(item["description"], f"{label} description", 500, required=False),
            "splits": splits,
        })
    return transactions


def _validate_documents(raw, label):
    if not isinstance(raw, list):
        raise MobileSyncError(f"{label}s must be a list.")
    rows, seen = [], set()
    for index, item in enumerate(raw):
        name = f"{label} {index + 1}"
        if not isinstance(item, dict) or set(item) != set(_DOC_FIELDS):
            raise MobileSyncError(f"{name} has missing or unknown fields.")
        doc_id = _text(item["id"], f"{name} id", 64, required=True)
        if doc_id in seen:
            raise MobileSyncError(f"{label} id {doc_id!r} appears more than once.")
        seen.add(doc_id)
        due_date = item["due_date"]
        rows.append({
            "id": doc_id,
            "number": _text(item["number"], f"{name} number", 64, required=False),
            "party_id": _text(item["party_id"], f"{name} party id", 64, required=False),
            "party_name": _text(item["party_name"], f"{name} party name", 200, required=False),
            "date": _date(item["date"], f"{name} date"),
            "due_date": _date(due_date, f"{name} due date") if due_date != "" else "",
            "status": _text(item["status"], f"{name} status", 30, required=True),
            "total": _amount_text(item["total"], f"{name} total"),
            "balance": _amount_text(item["balance"], f"{name} balance"),
        })
    return rows


def _validate_payroll(raw):
    if not isinstance(raw, list):
        raise MobileSyncError("payroll must be a list.")
    rows, seen = [], set()
    for index, item in enumerate(raw):
        name = f"Pay run {index + 1}"
        if not isinstance(item, dict) or set(item) != set(_PAYROLL_FIELDS):
            raise MobileSyncError(f"{name} has missing or unknown fields.")
        run_id = _text(item["id"], f"{name} id", 64, required=True)
        if run_id in seen:
            raise MobileSyncError(f"Pay run id {run_id!r} appears more than once.")
        seen.add(run_id)
        period_end = _date(item["period_end"], f"{name} period end")
        year = item["year"]
        if type(year) is not int or year != int(period_end[:4]):
            raise MobileSyncError(f"{name} year must be the whole-number year of period_end.")
        employees = item["employee_count"]
        if type(employees) is not int or employees < 0:
            raise MobileSyncError(f"{name} employee_count must be a whole number of zero or more.")
        rows.append({
            "id": run_id, "period_end": period_end, "year": year, "employee_count": employees,
            "gross": _amount_text(item["gross"], f"{name} gross"),
            "net": _amount_text(item["net"], f"{name} net"),
            "employee_taxes": _amount_text(item["employee_taxes"], f"{name} employee taxes"),
            "employer_taxes": _amount_text(item["employer_taxes"], f"{name} employer taxes"),
        })
    return rows


def validate_pack(pack):
    """Check the exact pack format. Returns a clean copy. Raises MobileSyncError on any defect."""
    if not isinstance(pack, dict):
        raise MobileSyncError("Sync file must be a JSON object.")
    missing = sorted(_TOP_REQUIRED - set(pack))
    if missing:
        raise MobileSyncError(f"Sync file is missing: {', '.join(missing)}.")
    unknown = sorted(set(pack) - _TOP_ALLOWED)
    if unknown:
        raise MobileSyncError(f"Sync file has unknown fields: {', '.join(unknown)}.")
    if pack["format"] != FORMAT:
        raise MobileSyncError(f"Sync file format must be {FORMAT}.")
    company = pack["company"]
    if not isinstance(company, dict) or set(company) != {"name", "currency"}:
        raise MobileSyncError("Sync file company must have name and currency.")
    company = {"name": _text(company["name"], "Company name", 200, required=False),
               "currency": _text(company["currency"], "Currency", 3, required=True)}
    if len(company["currency"]) != 3:
        raise MobileSyncError("Currency must be a three-letter code.")
    accounts = _validate_accounts(pack["accounts"])
    transactions = _validate_transactions(pack["transactions"], {a["id"] for a in accounts})
    deleted = pack.get("deleted_transactions", [])
    if not isinstance(deleted, list) or any(not isinstance(i, str) or not i for i in deleted):
        raise MobileSyncError("deleted_transactions must be a list of transaction ids.")
    if len(set(deleted)) != len(deleted):
        raise MobileSyncError("deleted_transactions has a duplicate id.")
    if set(deleted) & {t["id"] for t in transactions}:
        raise MobileSyncError("A transaction cannot be both in transactions and deleted_transactions.")
    return {
        "format": FORMAT,
        "company": company,
        "revision": _text(pack["revision"], "Revision", 64, required=True),
        "base_revision": _text(pack["base_revision"], "Base revision", 64, required=False),
        "exported_at": _text(pack["exported_at"], "Export time", 40, required=True),
        "accounts": accounts,
        "transactions": transactions,
        "deleted_transactions": list(deleted),
        "invoices": _validate_documents(pack.get("invoices", []), "Invoice"),
        "bills": _validate_documents(pack.get("bills", []), "Bill"),
        "payroll": _validate_payroll(pack.get("payroll", [])),
    }


def parse_pack(text):
    """Parse JSON text and validate it."""
    try:
        raw = json.loads(text)
    except (TypeError, ValueError) as error:
        raise MobileSyncError(f"Sync file is not valid JSON: {error}") from None
    return validate_pack(raw)


def pack_to_json(pack):
    """Deterministic JSON text for a validated pack."""
    return json.dumps(validate_pack(pack), sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def _validate_snapshot(raw):
    old_shape = {"accounts", "transactions"}
    new_shape = old_shape | set(_READ_ONLY)
    if not isinstance(raw, dict) or set(raw) not in (old_shape, new_shape):
        raise MobileSyncError("A saved sync snapshot has an unexpected shape.")
    accounts = _validate_accounts(raw["accounts"])
    transactions = _validate_transactions(raw["transactions"], {a["id"] for a in accounts})
    snapshot = {"accounts": accounts, "transactions": transactions}
    for section in _READ_ONLY:
        if section in raw:
            if section == "payroll":
                snapshot[section] = _validate_payroll(raw[section])
            else:
                snapshot[section] = _validate_documents(raw[section], section[:-1].capitalize())
        else:
            snapshot[section] = []
    return snapshot


def _decimal_from_native(value):
    if isinstance(value, dict) and set(value) == {"num", "denom"}:
        if type(value["num"]) is not int or type(value["denom"]) is not int or value["denom"] <= 0:
            raise MobileSyncError("A saved transaction has an invalid amount.")
        return money(Decimal(value["num"]) / Decimal(value["denom"]))
    return money(value)


def _split_from_native(split):
    amount = _decimal_from_native(split.get("value", split.get("amount")))
    return {"account_id": split["account_id"], "amount": f"{amount:.2f}",
            "memo": split.get("memo", "") if isinstance(split.get("memo", ""), str) else ""}


def build_snapshot(store, service=None):
    """Current accounts and transactions from the saved chart and the native read-back.

    When no service is given, or the service returns no transaction read-back (the demo
    test double), saved postings are used instead. Accounts come from the saved chart; a
    company without a saved chart (the demo) uses the engine's account list.
    """
    from aera.chart_records import read_chart
    chart = read_chart(store)
    book_accounts, native_transactions = (), None
    if service is not None:
        try:
            _snapshot, native = service.inspect(store.path)
        except (ValueError, OSError, RuntimeError) as error:
            raise MobileSyncError(f"Could not read the ledger: {error}") from None
        book_accounts = getattr(getattr(native, "book", None), "accounts", ()) or ()
        details = getattr(native, "details", None) or {}
        if isinstance(details.get("transactions"), list):
            native_transactions = details["transactions"]
    if chart is not None:
        accounts = [{"id": a["account_id"], "name": a["name"], "type": a["account_type"],
                     "parent_id": a["parent_id"] or "", "placeholder": bool(a["placeholder"])}
                    for a in chart["accounts"]]
    else:
        accounts = [{"id": a.account_id, "name": a.account_id, "type": a.account_type,
                     "parent_id": "", "placeholder": bool(a.placeholder)}
                    for a in book_accounts if a.account_type != "ROOT" and not a.placeholder]
    accounts.sort(key=lambda a: a["id"])
    transactions = []
    if native_transactions is not None:
        for row in native_transactions:
            transactions.append({
                "id": row["id"],
                "date": row["posted_on"],
                "number": row.get("number") or "",
                "description": row.get("description") or "",
                "splits": sorted((_split_from_native(s) for s in row.get("splits", [])),
                                 key=lambda s: (s["account_id"], s["amount"], s["memo"])),
            })
    else:
        seen = set()
        for posting in read_postings(store):
            txn_id = posting.get("native_transaction_id") or posting["command_id"]
            if txn_id in seen:
                raise MobileSyncError(f"Two saved postings share transaction id {txn_id!r}.")
            seen.add(txn_id)
            splits = []
            for account_id, value in posting["splits"]:
                amount = money(value)
                splits.append({"account_id": account_id, "amount": f"{amount:.2f}", "memo": ""})
            transactions.append({
                "id": txn_id,
                "date": posting["posted_on"],
                "number": "",
                "description": posting.get("description") or "",
                "splits": sorted(splits, key=lambda s: (s["account_id"], s["amount"], s["memo"])),
            })
    transactions.sort(key=lambda t: (t["date"], t["id"]))
    try:
        from aera.party_book import list_documents, list_parties
        from aera.payroll_summary import saved_runs
        parties = {p["id"]: p["name"] for p in list_parties(store)}
        read_only = {}
        for section, kind in (("invoices", "AR"), ("bills", "AP")):
            read_only[section] = [{
                "id": row["id"],
                "number": row.get("number") or row["id"],
                "party_id": row.get("party_id") or "",
                "party_name": parties.get(row.get("party_id"), ""),
                "date": row["posted_on"],
                "due_date": row.get("due_on") or "",
                "status": row["status"],
                "total": f"{money(row['total']):.2f}",
                "balance": f"{money(row['balance']):.2f}",
            } for row in list_documents(store, kind)]
        payroll = []
        for run in sorted(saved_runs(store), key=lambda r: (r.pay_date, r.run_id)):
            results = run.results
            def total(key):
                return sum((getattr(result, key) for result in results), Decimal("0.00"))
            employee_taxes = (total("income_tax") + total("state_income_tax") + total("ss_employee")
                              + total("medicare_employee") + total("additional_medicare"))
            employer_taxes = total("ss_employer") + total("medicare_employer") + total("futa_employer")
            payroll.append({
                "id": run.run_id,
                "period_end": run.pay_date.isoformat(),
                "year": run.pay_date.year,
                "employee_count": len({result.employee_id for result in results}),
                "gross": f"{money(total('gross')):.2f}",
                "net": f"{money(total('net_pay')):.2f}",
                "employee_taxes": f"{money(employee_taxes):.2f}",
                "employer_taxes": f"{money(employer_taxes):.2f}",
            })
        read_only["payroll"] = payroll
    except MobileSyncError:
        raise
    except (ValueError, KeyError, TypeError, AttributeError, OSError) as error:
        raise MobileSyncError(f"Company data cannot be sent to the phone: {error}") from None
    snapshot = {"accounts": sorted(accounts, key=lambda a: a["id"]), "transactions": transactions}
    snapshot.update(read_only)
    try:
        return _validate_snapshot(snapshot)
    except MobileSyncError as error:
        raise MobileSyncError(f"Company data cannot be sent to the phone: {error}") from None


def _empty_state():
    return {"snapshots": {}, "order": [], "id_map": {}, "last_import": None}


def _load_state(store):
    raw = load_state(store).get(GROUP)
    if raw is None:
        return _empty_state()
    if not isinstance(raw, dict) or set(raw) != {"snapshots", "order", "id_map", "last_import"}:
        raise MobileSyncError("Saved mobile sync state has an unexpected shape.")
    snapshots, order, id_map = raw["snapshots"], raw["order"], raw["id_map"]
    if not isinstance(snapshots, dict) or not isinstance(order, list) or not isinstance(id_map, dict):
        raise MobileSyncError("Saved mobile sync state has an unexpected shape.")
    for key in order:
        if key not in snapshots:
            raise MobileSyncError("Saved mobile sync state is damaged: a revision has no snapshot.")
    for old, new in id_map.items():
        if not isinstance(old, str) or not isinstance(new, str):
            raise MobileSyncError("Saved mobile sync state is damaged: bad id map.")
    if raw["last_import"] is not None and not isinstance(raw["last_import"], dict):
        raise MobileSyncError("Saved mobile sync state is damaged: bad last import.")
    return {"snapshots": {k: _validate_snapshot(v) for k, v in snapshots.items()},
            "order": list(order), "id_map": dict(id_map), "last_import": raw["last_import"]}


def _save_state(store, state):
    update_group(store, GROUP, _empty_state, lambda _current: (state, None))


def sync_status(store):
    """Summaries for the page: last import, saved revisions and the current snapshot counts."""
    state = _load_state(store)
    snapshots = state["order"]
    latest = state["snapshots"][snapshots[-1]] if snapshots else None
    return {"revisions": list(snapshots), "last_import": state["last_import"],
            "accounts": len(latest["accounts"]) if latest else 0,
            "transactions": len(latest["transactions"]) if latest else 0,
            "invoices": len(latest["invoices"]) if latest else 0,
            "bills": len(latest["bills"]) if latest else 0,
            "payroll": len(latest["payroll"]) if latest else 0}


def export_pack(store, *, service=None, now=None):
    """Make a sync pack from the current company and remember its snapshot under a new revision."""
    state = _load_state(store)
    snapshot = build_snapshot(store, service)
    metadata = store.read().metadata
    revision = uuid4().hex
    stamp = now if now is not None else datetime.now(timezone.utc)
    if isinstance(stamp, str):
        exported_at = stamp
    else:
        exported_at = stamp.astimezone(timezone.utc).isoformat(timespec="seconds")
    pack = validate_pack({
        "format": FORMAT,
        "company": {"name": metadata.get("name", "") or "", "currency": metadata.get("currency", "USD")},
        "revision": revision,
        "base_revision": "",
        "exported_at": exported_at,
        "accounts": snapshot["accounts"],
        "transactions": snapshot["transactions"],
        "deleted_transactions": [],
        "invoices": snapshot["invoices"],
        "bills": snapshot["bills"],
        "payroll": snapshot["payroll"],
    })
    state["snapshots"][revision] = snapshot
    state["order"] = (state["order"] + [revision])[-MAX_REVISIONS:]
    for old in list(state["snapshots"]):
        if old not in state["order"]:
            del state["snapshots"][old]
    _save_state(store, state)
    return pack


def _norm_transaction(transaction):
    """Comparable form used by the merge. The number is left out: Aera edits do not set it."""
    return (
        transaction["date"],
        transaction["description"],
        tuple(sorted((s["account_id"], s["amount"], s["memo"]) for s in transaction["splits"])),
    )


def merge(base, desktop, incoming):
    """Pure three-way merge of transaction snapshots.

    base/desktop/incoming are snapshot-shaped dicts (accounts, transactions); incoming may
    also carry ``deleted_transactions``. Returns a dict with:
      operations: list of {action: "add"|"update"|"delete", id, transaction} (sorted add, update, delete),
      conflicts: list of {id, reason},
      kept_desktop: ids changed on the desktop and not touched on the phone,
      skipped: mobile changes already present on the desktop.
    Nothing is applied here.
    """
    base_tx = {t["id"]: _norm_transaction(t) for t in base["transactions"]}
    desktop_tx = {t["id"]: _norm_transaction(t) for t in desktop["transactions"]}
    incoming_rows = {t["id"]: t for t in incoming["transactions"]}
    incoming_tx = {t["id"]: _norm_transaction(t) for t in incoming["transactions"]}
    deleted = set(incoming.get("deleted_transactions", []))
    operations, conflicts, kept, skipped = [], [], [], []
    candidates = sorted(set(base_tx) | set(desktop_tx) | set(incoming_tx) | deleted)
    for txn_id in candidates:
        base_value = base_tx.get(txn_id)
        desktop_present = txn_id in desktop_tx
        desktop_value = desktop_tx.get(txn_id)
        desktop_changed = (desktop_present != (base_value is not None)) or \
            (desktop_present and desktop_value != base_value)
        if txn_id in deleted:
            if base_value is None:
                conflicts.append({"id": txn_id, "reason": "the phone deleted a transaction that was not in its sync file"})
                continue
            incoming_present, incoming_value = False, None
        elif txn_id in incoming_tx:
            incoming_present, incoming_value = True, incoming_tx[txn_id]
        else:
            if base_value is None:
                continue  # a desktop-only transaction; the phone never saw it
            incoming_present, incoming_value = True, base_value  # omitted = unchanged
        incoming_changed = (incoming_present != (base_value is not None)) or \
            (incoming_present and incoming_value != base_value)
        if not incoming_changed:
            if desktop_changed:
                kept.append(txn_id)
            continue
        if not desktop_changed:
            if not incoming_present:
                operations.append({"action": "delete", "id": txn_id, "transaction": None})
            elif base_value is None:
                operations.append({"action": "add", "id": txn_id, "transaction": incoming_rows[txn_id]})
            else:
                operations.append({"action": "update", "id": txn_id, "transaction": incoming_rows[txn_id]})
            continue
        if incoming_value == desktop_value:
            skipped.append(txn_id)
            continue
        if not incoming_present:
            reason = "the phone deleted it, but the desktop changed it"
        elif not desktop_present:
            reason = "the phone changed it, but the desktop deleted it"
        elif base_value is None:
            reason = "both sides added a different transaction with the same id"
        else:
            reason = "both sides changed it differently"
        conflicts.append({"id": txn_id, "reason": reason})
    order = {"add": 0, "update": 1, "delete": 2}
    operations.sort(key=lambda op: (order[op["action"]], op["id"]))
    return {"operations": operations, "conflicts": conflicts, "kept_desktop": kept, "skipped": skipped}


def _accounts_equal(left, right):
    key = lambda rows: sorted((a["id"], a["name"], a["type"], a["parent_id"], a["placeholder"]) for a in rows)
    return key(left) == key(right)


def import_pack(store, pack, *, service, actor=ACTOR, reason=REASON, now=None):
    """Apply the phone's changes after a three-way comparison with the stored base snapshot.

    ``pack`` is a dict or JSON text. Returns a summary dict. Raises MobileSyncConflict (no
    change was written) when both sides changed the same transaction, or MobileSyncError
    for any other refusal. A change refused by the ledger service part-way through a
    multi-change import is reported with the count already applied.
    """
    incoming = parse_pack(pack) if isinstance(pack, str) else validate_pack(pack)
    if not isinstance(actor, str) or not actor.strip() or len(actor.strip()) > 100:
        raise MobileSyncError("Actor must be 1 to 100 characters.")
    actor = actor.strip()
    if not isinstance(reason, str) or not reason.strip() or len(reason.strip()) > 500:
        raise MobileSyncError("A reason of 1 to 500 characters is required.")
    reason = reason.strip()
    state = _load_state(store)
    base_revision = incoming["base_revision"]
    if not base_revision:
        raise MobileSyncError("This sync file was not made from an Aera export (it has no base revision). "
                              "Export a new sync file from Aera. Nothing was changed.")
    base = state["snapshots"].get(base_revision)
    if base is None:
        raise MobileSyncError("This sync file is based on an earlier export that Aera no longer keeps. "
                              "Export a new sync file from Aera. Nothing was changed.")
    changed = [section for section in _READ_ONLY if incoming[section] != base[section]]
    if changed:
        raise MobileSyncError(
            f"Read-only Aera data changed on the phone: {', '.join(changed)}. Nothing was changed. "
            "Export a new sync file from Aera and open it on the phone again.")
    if service is None:
        raise MobileSyncError("Changing postings needs the native GnuCash engine, which is not configured "
                              "(AERA_GNUCASH_PYTHON). Nothing was changed.")
    conflicts = []
    if not _accounts_equal(incoming["accounts"], base["accounts"]):
        conflicts.append({"id": "(accounts)", "reason": "accounts cannot be changed from the phone"})
    desktop = build_snapshot(store, service)
    desktop_ids = {a["id"] for a in desktop["accounts"]}
    result = merge(base, desktop, incoming)
    conflicts.extend(result["conflicts"])
    desktop_raw = {t["id"]: t for t in desktop["transactions"]}
    id_map = state["id_map"]
    operations, skipped = [], list(result["skipped"])
    for op in result["operations"]:
        txn = op["transaction"]
        if txn is not None:
            missing = sorted({s["account_id"] for s in txn["splits"]} - desktop_ids)
            if missing:
                conflicts.append({"id": op["id"], "reason": f"account {missing[0]} is not in the desktop company"})
                continue
        if op["action"] == "add" and op["id"] in id_map:
            mapped = id_map[op["id"]]
            if mapped in desktop_raw and _norm_transaction(desktop_raw[mapped]) == _norm_transaction(txn):
                skipped.append(op["id"])  # this add was applied by an earlier import of the same file
                continue
            conflicts.append({"id": op["id"], "reason": "this id was already imported with different data"})
            continue
        operations.append(op)
    if conflicts:
        raise MobileSyncConflict(conflicts)

    stamp = now if now is not None else datetime.now(timezone.utc)
    at = stamp if isinstance(stamp, str) else stamp.astimezone(timezone.utc).isoformat(timespec="seconds")
    applied = {"posted": [], "updated": [], "deleted": []}
    metadata = store.read().metadata
    try:
        for op in operations:
            if op["action"] == "add":
                txn = op["transaction"]
                command = PostingCommand(
                    str(uuid4()), metadata["company_id"], txn["date"], metadata.get("currency", "USD"),
                    txn["description"],
                    tuple(SplitInput(s["account_id"], s["amount"], s["memo"]) for s in txn["splits"]))
                receipt = post_and_record(service, store.path, command, actor=actor)
                id_map[op["id"]] = receipt.native_transaction_id
                applied["posted"].append(op["id"])
            elif op["action"] == "update":
                txn = op["transaction"]
                service.edit_transaction(
                    store.path, command_id=str(uuid4()), transaction_id=op["id"],
                    description=txn["description"], posted_on=txn["date"],
                    splits=tuple(SplitInput(s["account_id"], s["amount"], s["memo"]) for s in txn["splits"]),
                    reason=reason, expected_generation=store.read().generation, actor=actor, approved=True)
                applied["updated"].append(op["id"])
            else:
                service.delete_transaction(
                    store.path, command_id=str(uuid4()), transaction_id=op["id"], reason=reason,
                    expected_generation=store.read().generation, actor=actor, approved=True)
                applied["deleted"].append(op["id"])
    except (ValueError, PermissionError, RuntimeError, OSError) as error:
        done = len(applied["posted"]) + len(applied["updated"]) + len(applied["deleted"])
        state["id_map"] = id_map
        state["last_import"] = {"at": at, "base_revision": base_revision, "ok": False,
                                "error": str(error), "posted": len(applied["posted"]),
                                "updated": len(applied["updated"]), "deleted": len(applied["deleted"])}
        _save_state(store, state)
        raise MobileSyncError(
            f"Change refused after {done} change(s) were applied: {error}. "
            "Export a new sync file from Aera and check the ledger. Nothing further was changed.") from None
    state["id_map"] = id_map
    state["last_import"] = {"at": at, "base_revision": base_revision, "ok": True,
                            "posted": len(applied["posted"]), "updated": len(applied["updated"]),
                            "deleted": len(applied["deleted"]), "skipped": len(skipped)}
    _save_state(store, state)
    return {"base_revision": base_revision, "at": at, "posted": applied["posted"],
            "updated": applied["updated"], "deleted": applied["deleted"], "skipped": skipped,
            "kept_desktop": result["kept_desktop"]}
