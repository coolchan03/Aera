"""Company workflows sharing one validation and native publication boundary."""
from dataclasses import asdict, dataclass
from pathlib import Path
import re
import sqlite3
from uuid import UUID, uuid4

from datetime import date
from decimal import Decimal, InvalidOperation
from fractions import Fraction
import hashlib
import json

from . import security
from .account_merge import check_merge, moved_records
from .account_changes import account_identity, create_spec, import_rows, update_changes, validate_import_specs
from .company_records import load_state
from .reconciliation import Item, reconcile as reconcile_statement
from .chart_records import save_chart
from .records_store import encode_records
from .models import PostingCommand, SplitInput
from .storage import CompanyStore, PeriodLocked, RevisionConflict
from .templates import TEMPLATES
from .validation import _native_text, validate_posting

@dataclass(frozen=True)
class CompanyProfile:
    company_id: str
    name: str
    template: str
    currency: str
    fiscal_year_start_month: int
    fraction: int = 100

def validate_profile(name, template="business", currency="USD", fiscal_year_start_month=1):
    if not _native_text(name) or not name.strip() or len(name) > 200:
        raise ValueError("Company name must contain 1 to 200 valid text characters.")
    if not isinstance(template, str) or template not in TEMPLATES:
        raise ValueError("Choose business, hoa, nonprofit, or government.")
    if currency != "USD":
        raise ValueError("This foundation supports USD companies only.")
    if type(fiscal_year_start_month) is not int or not 1 <= fiscal_year_start_month <= 12:
        raise ValueError("Fiscal year start month must be an integer from 1 to 12.")
    return CompanyProfile(str(uuid4()), name.strip(), template, currency, fiscal_year_start_month)

_RESERVED = re.compile(r"(?i)(CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9\u00b9\u00b2\u00b3]|LPT[1-9\u00b9\u00b2\u00b3])(?:\.|$)")

def company_path(value):
    path = Path(value)
    if path.suffix.lower() != ".aera":
        raise ValueError("Choose a file with the .aera extension; extensions are never changed silently.")
    for part in path.parts:
        if part == path.anchor:
            continue
        if part.endswith((" ", ".")) or _RESERVED.match(part):
            raise ValueError("Company paths cannot contain reserved names or trailing spaces/dots.")
        if any(ord(ch) < 32 or ch in '<>:"|?*' for ch in part):
            raise ValueError("Company path contains a Windows-invalid character.")
    return path.absolute()

def command_from_dict(value):
    if not isinstance(value, dict):
        raise ValueError("Posting JSON must be an object.")
    required = {"command_id", "company_id", "posted_on", "currency", "description", "splits"}
    if not required <= value.keys() or value.keys() - required - {"kind"}:
        raise ValueError("Posting JSON has missing or unknown fields.")
    if not isinstance(value["splits"], list):
        raise ValueError("Posting splits must be a JSON array.")
    splits = []
    for item in value["splits"]:
        if not isinstance(item, dict) or not {"account_id", "value"} <= item.keys() \
                or item.keys() - {"account_id", "value", "memo"}:
            raise ValueError("A split requires account_id, value, and optional memo.")
        splits.append(SplitInput(item["account_id"], item["value"], item.get("memo", "")))
    return PostingCommand(value["command_id"], value["company_id"], value["posted_on"],
                          value["currency"], value["description"], tuple(splits),
                          value.get("kind", "journal"))

def _native_guid(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{32}", value) or value == "0" * 32:
        raise ValueError("A native transaction identity is required.")
    return value

def _decimal_text(numeric):
    exact = Fraction(numeric["num"], numeric["denom"]) * 100
    if exact.denominator != 1:
        raise ValueError("Native value is not a whole number of cents.")
    cents = exact.numerator
    return ("-" if cents < 0 else "") + f"{abs(cents) // 100}.{abs(cents) % 100:02d}"

def _transaction_snapshot(transaction):
    """Audit snapshot: date, description and each split's account, exact value and memo."""
    return {"posted_on": transaction["posted_on"], "description": transaction["description"],
            "splits": [{"account_id": s["account_id"], "value": _decimal_text(s["value"]), "memo": s["memo"]}
                       for s in transaction["splits"]]}

def _linked_documents(store, transaction_id):
    """Saved invoice, bill and payment links (group arap_links) whose native transaction is transaction_id."""
    rows = load_state(store).get("arap_links") or []
    return [{"key": r["key"], "kind": r["kind"], "doc_id": r["doc_id"], "payment_id": r["payment_id"],
             "native_transaction_id": r["native_transaction_id"]}
            for r in rows if r.get("native_transaction_id") == transaction_id and not r.get("broken_by")]

def _bank_lines_pointing(store, transaction_id):
    """Saved bank lines whose posting is this native transaction (the line's command ID is the saved posting's)."""
    state = load_state(store)
    command_ids = {p.get("command_id") for p in (state.get("postings") or [])
                   if p.get("native_transaction_id") == transaction_id}
    book = state.get("bank_lines")
    if book is None or not command_ids:
        return []
    return [{"provider_id": line.provider_id, "command_id": line.command_id, "date": line.date,
             "amount": format(line.amount, "f"), "description": line.description, "status": line.status}
            for line in book.lines if line.command_id in command_ids]

def _document_label(link):
    if link["kind"] == "payment":
        return f"payment {link['payment_id']} on {link['doc_id']}"
    return f"{'invoice' if link['kind'] == 'AR' else 'bill'} {link['doc_id']}"

def _post_authority(approved, actor, expected_generation):
    if approved is not True:
        raise PermissionError("Posting requires explicit approval.")
    if not _native_text(actor) or not actor.strip() or len(actor) > 200:
        raise ValueError("An explicit actor of at most 200 characters is required.")
    if type(expected_generation) is not int or expected_generation < 0:
        raise ValueError("Expected generation must be a nonnegative integer.")

class CompanyService:
    def __init__(self, engine):
        self.engine = engine

    def create(self, path, *, name, template="business", currency="USD",
               fiscal_year_start_month=1, password=None, admin_user=None):
        path = company_path(path)
        if path.exists():
            raise FileExistsError(path)
        if not path.parent.is_dir():
            raise FileNotFoundError(path.parent)
        if password is not None and not isinstance(password, str):
            raise ValueError("Company password must be text.")
        profile = validate_profile(name, template, currency, fiscal_year_start_month)
        native = self.engine.create(profile, TEMPLATES[template])
        if native.book.company_id != profile.company_id or native.book.currency != profile.currency:
            raise ValueError("Native company identity does not match the requested profile.")
        metadata = asdict(profile)
        metadata.update({"security": "plaintext-development",
                         "native_engine": native.details.get("runtime", {"name": "GnuCash"})})
        store = CompanyStore.create(path, metadata, native.native_payload, password=password)
        # A new company starts with an empty audit group, so it can reconcile with no changes.
        store.save_records(encode_records({"audit": []}))
        if native.details.get("accounts"):
            # Account types and cash accounts are saved from the native chart so reports can read them.
            save_chart(store, native.details["accounts"])
        return store

    def create_account(self, path, *, command_id, name, account_type, parent_id, code="",
                       description="", placeholder=False, expected_generation, actor, approved=False, role=None):
        actor = security.resolve_actor(path, "accounts", actor, role=role)
        spec = create_spec(name, account_type=account_type, parent_id=parent_id, code=code,
                           description=description, placeholder=placeholder)
        return self._account_change(path, command_id, "create", spec, None,
                                    expected_generation, actor, approved)

    def update_account(self, path, *, command_id, account_id, changes, expected_generation, actor,
                       approved=False, role=None):
        actor = security.resolve_actor(path, "accounts", actor, role=role)
        account_id = account_identity(account_id)
        checked = update_changes(changes)
        return self._account_change(path, command_id, "update", checked, account_id,
                                    expected_generation, actor, approved)

    def delete_account(self, path, *, command_id, account_id, expected_generation, actor, approved=False, role=None):
        """Delete one account with no children and no postings. The root account is refused."""
        actor = security.resolve_actor(path, "accounts", actor, role=role)
        account_id = account_identity(account_id)
        return self._account_change(path, command_id, "delete", {}, account_id,
                                    expected_generation, actor, approved)

    def merge_accounts(self, path, *, command_id, source_id, target_id, expected_generation, actor, approved=False,
                       role=None):
        """Merge source into target: postings move natively and every saved reference moves in the same write."""
        actor = security.resolve_actor(path, "accounts", actor, role=role)
        return self._account_change(path, command_id, "merge", {"target_id": account_identity(target_id)},
                                    account_identity(source_id), expected_generation, actor, approved)

    def _account_change(self, path, command_id, action, body, account_id, expected_generation, actor, approved):
        """Create, edit or delete one account through the native engine. Idempotent by command id. The
        request hash covers the full request, so a reused command id with other content is a conflict."""
        _post_authority(approved, actor, expected_generation)
        if not isinstance(command_id, str) or not command_id:
            raise ValueError("A command ID is required.")
        store = CompanyStore(company_path(path))
        snapshot = store.read()
        native = self.engine.inspect(snapshot.native_payload, snapshot.metadata)
        request = {"action": action, "account_id": account_id, "body": body}
        request_hash = hashlib.sha256(json.dumps(request, sort_keys=True, separators=(",", ":"),
                                                 allow_nan=False).encode("utf-8")).hexdigest()
        existing = store.get_receipt(command_id, request_hash)
        if existing is not None:
            save_chart(store, native.details["accounts"])
            return existing
        if snapshot.generation != expected_generation:
            raise RevisionConflict("Company changed; reload and validate again.")
        from .postings import read_postings
        accounts = {a["id"]: a for a in native.details.get("accounts", ())}
        if action == "create":
            parent = accounts.get(body["parent_id"])
            if parent is None:
                raise ValueError("The parent account is not in this company.")
            if body["code"] and any(a["code"] == body["code"] for a in accounts.values()):
                raise ValueError("An account with this code already exists.")
            result = self.engine.create_account(snapshot.native_payload, snapshot.metadata, body)
            action_name = "account.created"
            target = result.account_id
        elif action == "update":
            if account_id not in accounts or accounts[account_id]["type"] == "ROOT":
                raise ValueError("The account to edit is not in this company.")
            if "code" in body and body["code"] and any(
                    a["code"] == body["code"] and a["id"] != account_id for a in accounts.values()):
                raise ValueError("An account with this code already exists.")
            if "parent_id" in body:
                new_parent = accounts.get(body["parent_id"])
                if new_parent is None:
                    raise ValueError("The new parent account is not in this company.")
                if new_parent["type"] != "ROOT" and not new_parent["placeholder"]:
                    raise ValueError("The new parent must be a placeholder (group) account or top level.")
                cursor = new_parent
                while cursor is not None:
                    if cursor["id"] == account_id:
                        raise ValueError("An account cannot be moved under itself or one of its children.")
                    cursor = accounts.get(cursor["parent_id"]) if cursor.get("parent_id") else None
            if body.get("placeholder") is True and not accounts[account_id]["placeholder"]:
                postings = read_postings(store)
                if any(account_id in {account for account, _value in p["splits"]} for p in postings):
                    raise ValueError("An account with postings cannot become a placeholder.")
            result = self.engine.update_account(snapshot.native_payload, snapshot.metadata, account_id, body)
            action_name = "account.updated"
            target = account_id
        elif action == "merge":
            check_merge(accounts, account_id, body["target_id"])
            result = self.engine.merge_accounts(snapshot.native_payload, snapshot.metadata, account_id,
                                                body["target_id"])
            action_name = "account.merged"
            target = account_id
        else:
            target = account_id
            if target not in accounts or accounts[target]["type"] == "ROOT":
                raise ValueError("The account to delete is not in this company.")
            if any(a["parent_id"] == target for a in accounts.values()):
                raise ValueError("The account has child accounts; delete or move them first.")
            postings = read_postings(store)
            if any(target in {account for account, _value in p["splits"]} for p in postings):
                raise ValueError("The account has postings; its splits cannot be deleted.")
            result = self.engine.delete_account(snapshot.native_payload, snapshot.metadata, target)
            action_name = "account.deleted"
        if result.book.company_id != snapshot.metadata["company_id"]:
            raise ValueError("Native worker returned a different company.")
        after = {a["id"]: a for a in result.details["accounts"]}
        if action == "create":
            if target in accounts or set(after) != set(accounts) | {target}:
                raise ValueError("Native account create changed the account set unexpectedly.")
        elif action == "update":
            if target not in after or set(after) != set(accounts):
                raise ValueError("Native account edit changed the account set unexpectedly.")
        elif target in after or set(after) != set(accounts) - {target}:
            raise ValueError("Native account delete changed the account set unexpectedly.")
        # Every account other than the target must be unchanged by the native operation.
        for key, old in accounts.items():
            if key != target and after.get(key) != old:
                raise ValueError("Native account change altered another account; publication refused.")
        if action == "update":
            for key, value in body.items():
                field = "type" if key == "account_type" else key
                if after[target].get(field) != value:
                    raise ValueError("Native account read-back differs from the requested change; publication refused.")
        published = store.publish_account_change(
            expected_generation=expected_generation, command_id=command_id, request_hash=request_hash,
            native_payload=result.native_payload, account_id=target, actor=actor.strip(),
            action=action_name, move_records=None if action != "merge" else
            lambda text: moved_records(text, account_id, body["target_id"]))
        save_chart(store, result.details["accounts"])
        return published

    def import_chart(self, path, *, command_id, rows, expected_generation, actor, approved=False, role=None):
        """Import a chart list as new native accounts. Validated in full before any native call; one
        native operation creates all accounts and one receipt records it. Existing accounts are never
        changed. Idempotent by command ID: a retry with the same rows returns the same receipt."""
        actor = security.resolve_actor(path, "accounts", actor, role=role)
        _post_authority(approved, actor, expected_generation)
        if not isinstance(command_id, str) or not command_id:
            raise ValueError("A command ID is required.")
        checked = import_rows(rows)
        store = CompanyStore(company_path(path))
        snapshot = store.read()
        native = self.engine.inspect(snapshot.native_payload, snapshot.metadata)
        # The request hash covers the checked rows only, so a retry of the same import is recognised
        # before parent codes and duplicate codes are resolved against the company's changed chart.
        request = {"action": "import", "body": checked}
        request_hash = hashlib.sha256(json.dumps(request, sort_keys=True, separators=(",", ":"),
                                                 allow_nan=False).encode("utf-8")).hexdigest()
        existing = store.get_receipt(command_id, request_hash)
        if existing is not None:
            save_chart(store, native.details["accounts"])
            return existing
        accounts = {a["id"]: a for a in native.details.get("accounts", ())}
        root = next((a for a in accounts.values() if a["type"] == "ROOT"), None)
        if root is None:
            raise ValueError("This company has no native root account.")
        by_code = {a["code"]: a for a in accounts.values() if a["code"]}
        sibling_names = {(a["parent_id"], a["name"].lower()) for a in accounts.values()}
        new_codes = {}
        specs = []
        for index, row in enumerate(checked):
            code = row["code"]
            if code and (code in by_code or code in new_codes):
                raise ValueError("An account with this code already exists.")
            parent_code = row["parent_code"]
            if not parent_code:
                parent_id, parent_row, parent_key = root["id"], None, root["id"]
            elif parent_code in by_code:
                parent = by_code[parent_code]
                if parent["type"] != "ROOT" and not parent["placeholder"]:
                    raise ValueError(f"Parent {parent_code} is not a placeholder (group) account.")
                parent_id, parent_row, parent_key = parent["id"], None, parent["id"]
            elif parent_code in new_codes:
                parent_row = new_codes[parent_code]
                if not specs[parent_row]["placeholder"]:
                    raise ValueError(f"Parent {parent_code} must be a placeholder (group) account.")
                parent_id, parent_key = None, ("row", parent_row)
            else:
                raise ValueError(f"Parent code {parent_code} is not in this company or earlier in the file.")
            key = (parent_key, row["name"].lower())
            if key in sibling_names:
                raise ValueError("An account with this name already exists under the same parent.")
            sibling_names.add(key)
            if code:
                new_codes[code] = index
            specs.append({"name": row["name"], "code": code, "description": row["description"],
                          "account_type": row["account_type"], "placeholder": row["placeholder"],
                          "parent_id": parent_id, "parent_row": parent_row})
        specs = validate_import_specs(specs)
        if snapshot.generation != expected_generation:
            raise RevisionConflict("Company changed; reload and validate again.")
        result = self.engine.import_accounts(snapshot.native_payload, snapshot.metadata, specs)
        if result.book.company_id != snapshot.metadata["company_id"]:
            raise ValueError("Native worker returned a different company.")
        after = {a["id"]: a for a in result.details.get("accounts", ())}
        created = sorted(set(after) - set(accounts))
        if len(created) != len(specs) or set(accounts) - set(after):
            raise ValueError("Native chart import changed the account set unexpectedly.")
        for key, old in accounts.items():
            if after.get(key) != old:
                raise ValueError("Native chart import altered an existing account; publication refused.")
        remaining = list(created)
        row_ids = []
        for spec in specs:
            parent_id = spec["parent_id"] if spec["parent_id"] is not None else row_ids[spec["parent_row"]]
            expected = (spec["name"], spec["code"], spec["account_type"], spec["description"],
                        spec["placeholder"], parent_id)
            matches = [i for i in remaining if (after[i]["name"], after[i]["code"], after[i]["type"],
                                                after[i]["description"], after[i]["placeholder"],
                                                after[i]["parent_id"]) == expected]
            if len(matches) != 1:
                raise ValueError("Native chart import read-back differs from the request; publication refused.")
            row_ids.append(matches[0])
            remaining.remove(matches[0])
        published = store.publish_chart_import(
            expected_generation=expected_generation, command_id=command_id, request_hash=request_hash,
            native_payload=result.native_payload, account_ids=created, actor=actor.strip())
        save_chart(store, result.details["accounts"])
        return published

    def reconcile_splits(self, path, *, command_id, account_id, split_ids, statement_date, beginning, ending,
                         expected_generation, actor, approved=False, role=None):
        """Mark the named splits of one native account as reconciled on statement_date. Refused unless the
        statement ties exactly (aera.reconciliation.reconcile). Idempotent by command ID: a retry with the same
        content returns the existing receipt; the same ID with other content is a conflict."""
        actor = security.resolve_actor(path, "reconcile", actor, role=role)
        _post_authority(approved, actor, expected_generation)
        if not isinstance(command_id, str) or not command_id:
            raise ValueError("A command ID is required.")
        account_id = account_identity(account_id)
        if not isinstance(split_ids, (list, tuple)) or not split_ids or len(set(split_ids)) != len(split_ids):
            raise ValueError("Reconcile needs at least one split, each named once.")
        split_ids = sorted(account_identity(item) for item in split_ids)
        try:
            date.fromisoformat(statement_date)
            begin, end = Decimal(beginning), Decimal(ending)
        except (TypeError, ValueError, InvalidOperation):
            raise ValueError("Statement date must be YYYY-MM-DD and balances must be decimals.") from None
        if not begin.is_finite() or not end.is_finite():
            raise ValueError("Statement balances must be finite.")
        store = CompanyStore(company_path(path))
        snapshot = store.read()
        native = self.engine.inspect(snapshot.native_payload, snapshot.metadata)
        request = {"action": "reconcile", "account_id": account_id, "split_ids": split_ids,
                   "statement_date": statement_date, "beginning": str(begin), "ending": str(end)}
        request_hash = hashlib.sha256(json.dumps(request, sort_keys=True, separators=(",", ":"),
                                                 allow_nan=False).encode("utf-8")).hexdigest()
        existing = store.get_receipt(command_id, request_hash)
        if existing is not None:
            return existing
        if snapshot.generation != expected_generation:
            raise RevisionConflict("Company changed; reload and validate again.")
        if account_id not in {a.account_id for a in native.book.accounts}:
            raise ValueError("The account to reconcile is not in this company.")
        by_id = {s["id"]: (t, s) for t in native.details["transactions"] for s in t["splits"]}
        items = []
        for split_id in split_ids:
            if split_id not in by_id or by_id[split_id][1]["account_id"] != account_id:
                raise ValueError("A split does not belong to the account being reconciled. Nothing was written.")
            split = by_id[split_id][1]
            if split["reconcile"] == "y" and split["reconciled_at"][:10] != statement_date:
                raise ValueError("A split is already reconciled on another date. Nothing was written.")
            value = split["value"]
            items.append(Item(split_id, Decimal(value["num"]) / Decimal(value["denom"])))
        outcome = reconcile_statement(begin, end, items)
        if not outcome.balanced:
            raise ValueError(f"Difference {outcome.difference}: the statement does not tie. Nothing was written.")
        result = self.engine.reconcile(snapshot.native_payload, snapshot.metadata, account_id=account_id,
                                       split_ids=split_ids, statement_date=statement_date,
                                       beginning=str(begin), ending=str(end))
        if result.book.company_id != snapshot.metadata["company_id"]:
            raise ValueError("Native worker returned a different company.")
        return store.publish_reconciliation(
            expected_generation=expected_generation, command_id=command_id, request_hash=request_hash,
            native_payload=result.native_payload, account_id=account_id, actor=actor.strip(),
            split_count=len(split_ids))

    def unreconcile_splits(self, path, *, command_id, account_id, split_ids, expected_generation, actor,
                           approved=False, role=None):
        """Clear the reconcile flag on splits of one native account, undoing a reconciliation. Idempotent by
        command ID."""
        actor = security.resolve_actor(path, "reconcile", actor, role=role)
        _post_authority(approved, actor, expected_generation)
        account_id = account_identity(account_id)
        split_ids = sorted(account_identity(item) for item in split_ids)
        if not split_ids or len(set(split_ids)) != len(split_ids):
            raise ValueError("Undo needs at least one split, each named once.")
        store = CompanyStore(company_path(path))
        snapshot = store.read()
        request = {"action": "unreconcile", "account_id": account_id, "split_ids": split_ids}
        request_hash = hashlib.sha256(json.dumps(request, sort_keys=True, separators=(",", ":"),
                                                 allow_nan=False).encode("utf-8")).hexdigest()
        existing = store.get_receipt(command_id, request_hash)
        if existing is not None:
            return existing
        if snapshot.generation != expected_generation:
            raise RevisionConflict("Company changed; reload and validate again.")
        result = self.engine.unreconcile(snapshot.native_payload, snapshot.metadata, account_id=account_id,
                                         split_ids=split_ids)
        if result.book.company_id != snapshot.metadata["company_id"]:
            raise ValueError("Native worker returned a different company.")
        return store.publish_reconciliation(
            expected_generation=expected_generation, command_id=command_id, request_hash=request_hash,
            native_payload=result.native_payload, account_id=account_id, actor=actor.strip(),
            split_count=len(split_ids), action="reconciliation.undone")

    def edit_transaction(self, path, *, command_id, transaction_id, description, posted_on, splits, reason,
                         expected_generation, actor, approved=False, override_reconciled=False,
                         override_linked_documents=False, role=None):
        """Replace the description, date and splits of a posted transaction. Written natively and audited in
        one publication under command_id. A transaction with a reconciled split needs override_reconciled.
        A transaction posted for an invoice, bill or payment is refused unless override_linked_documents
        is set; the override is recorded as broken links in the audit entry. role is the web/API role when
        no desktop sign-in session exists; a desktop/MCP session always decides when present."""
        actor = security.resolve_actor(path, "edit", actor, role=role)
        if override_reconciled or override_linked_documents:
            security.check_permission(path, "override", role=role)
        return self._change_transaction(
            path, action="edit", command_id=command_id, transaction_id=transaction_id, description=description,
            posted_on=posted_on, splits=splits, reason=reason, expected_generation=expected_generation,
            actor=actor, approved=approved, override_reconciled=override_reconciled,
            override_linked_documents=override_linked_documents, role=role)

    def delete_transaction(self, path, *, command_id, transaction_id, reason, expected_generation, actor,
                           approved=False, override_reconciled=False, override_linked_documents=False, role=None):
        """Delete a posted transaction. Written natively and audited in one publication under command_id.
        Linked invoice, bill or payment postings need override_linked_documents (see edit_transaction)."""
        actor = security.resolve_actor(path, "delete", actor, role=role)
        if override_reconciled or override_linked_documents:
            security.check_permission(path, "override", role=role)
        return self._change_transaction(
            path, action="delete", command_id=command_id, transaction_id=transaction_id, description=None,
            posted_on=None, splits=None, reason=reason, expected_generation=expected_generation, actor=actor,
            approved=approved, override_reconciled=override_reconciled,
            override_linked_documents=override_linked_documents, role=role)

    def _change_transaction(self, path, *, action, command_id, transaction_id, description, posted_on, splits,
                            reason, expected_generation, actor, approved, override_reconciled,
                            override_linked_documents=False, role=None):
        _post_authority(approved, actor, expected_generation)
        if type(override_linked_documents) is not bool:
            raise ValueError("Linked-document override flag must be a boolean.")
        try:
            if UUID(command_id).int == 0:
                raise ValueError
        except (TypeError, ValueError, AttributeError):
            raise ValueError("A command ID (UUID) is required.") from None
        transaction_id = _native_guid(transaction_id)
        if type(override_reconciled) is not bool:
            raise ValueError("Override flag must be a boolean.")
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 500:
            raise ValueError("A reason of 1 to 500 characters is required. Nothing was written.")
        reason = reason.strip()
        store = CompanyStore(company_path(path))
        snapshot = store.read()
        native = self.engine.inspect(snapshot.native_payload, snapshot.metadata)
        metadata = snapshot.metadata
        posting = None
        if action == "edit":
            if not isinstance(splits, (list, tuple)) or not splits:
                raise ValueError("An edit needs splits.")
            command = PostingCommand(command_id, metadata["company_id"], posted_on, "USD", description,
                                     tuple(splits))
            posting = validate_posting(command, native.book)
        request = {"action": action, "transaction_id": transaction_id, "override_reconciled": override_reconciled,
                   "override_linked_documents": override_linked_documents,
                   "reason": reason, "posting": posting.as_dict() if posting is not None else None}
        request_hash = hashlib.sha256(json.dumps(request, sort_keys=True, separators=(",", ":"),
                                                 allow_nan=False).encode("utf-8")).hexdigest()
        # Retries are answered from the receipt before the target is looked up again: a deleted transaction
        # is no longer in the book.
        existing = store.get_receipt(command_id, request_hash)
        if existing is not None:
            return existing
        if snapshot.generation != expected_generation:
            raise RevisionConflict("Company changed; reload and validate again.")
        target = next((t for t in native.details["transactions"] if t["id"] == transaction_id), None)
        if target is None:
            raise ValueError("The transaction is not in this company. Nothing was written.")
        touched = any(s["reconcile"] == "y" for s in target["splits"])
        if touched and not override_reconciled:
            raise ValueError("The transaction touches a reconciled split; an explicit override is required. "
                             "Nothing was written.")
        linked = _linked_documents(store, transaction_id)
        if linked and not override_linked_documents:
            labels = "; ".join(_document_label(link) for link in linked)
            raise ValueError(f"This transaction is the posting for {labels}. Nothing was written. Change or "
                             "delete the document instead, or an owner override is required to break the link.")
        if snapshot.closed_through is not None and date.fromisoformat(target["posted_on"]) <= snapshot.closed_through:
            raise PeriodLocked("The transaction is in a closed accounting period.")
        if action == "edit":
            posting = validate_posting(command, native.book, snapshot.closed_through)
        before = _transaction_snapshot(target)
        pointing = _bank_lines_pointing(store, transaction_id)
        if action == "edit":
            result = self.engine.edit_transaction(snapshot.native_payload, metadata, transaction_id, posting,
                                                  override_reconciled=override_reconciled)
        else:
            result = self.engine.delete_transaction(snapshot.native_payload, metadata, transaction_id,
                                                    override_reconciled=override_reconciled)
        if result.book.company_id != metadata["company_id"]:
            raise ValueError("Native worker returned a different company.")
        old_others = {t["id"]: t for t in native.details["transactions"] if t["id"] != transaction_id}
        new_others = {t["id"]: t for t in result.details["transactions"] if t["id"] != transaction_id}
        if old_others != new_others:
            raise ValueError("Native change altered another transaction; publication refused.")
        if action == "edit":
            changed = next(t for t in result.details["transactions"] if t["id"] == transaction_id)
            after = _transaction_snapshot(changed)
        else:
            after = {}
        audit = {"action": action, "transaction_id": transaction_id, "before": before, "after": after,
                 "reason": reason, "reconciled_touched": touched, "linked_documents_broken": linked,
                 "linked_bank_lines": [{"provider_id": line["provider_id"], "command_id": line["command_id"]}
                                       for line in pointing]}
        audit_role = security.effective_role(path, role)
        if audit_role is not None or override_reconciled or override_linked_documents:
            audit["authorization"] = {"role": audit_role or "", "override_reconciled": bool(override_reconciled),
                                      "override_linked_documents": bool(override_linked_documents)}
        groups = {}
        if linked:
            # The override breaks each linked row: it is marked with this command, not deleted.
            broken = {link["key"] for link in linked}
            groups["arap_links"] = [dict(r, broken_by=command_id) if r["key"] in broken and not r.get("broken_by")
                                    else r for r in (load_state(store).get("arap_links") or [])]
        saved = load_state(store).get("postings")
        if saved is not None and any(p.get("native_transaction_id") == transaction_id for p in saved):
            # The register reads saved postings, so they follow the native change: edited in place or removed.
            if action == "edit":
                groups["postings"] = [
                    dict(p, posted_on=posting.posted_on.isoformat(), description=posting.description,
                         splits=[[s.account_id, s.value] for s in splits])
                    if p.get("native_transaction_id") == transaction_id else p for p in saved]
            else:
                groups["postings"] = [p for p in saved if p.get("native_transaction_id") != transaction_id]
        return store.publish_audited_change(
            expected_generation=expected_generation, command_id=command_id, request_hash=request_hash,
            native_payload=result.native_payload, native_transaction_id=transaction_id, actor=actor.strip(),
            audit=audit, groups=groups or None)

    def bank_lines_for_transaction(self, path, transaction_id):
        """Saved bank lines that point to this posting. Shown as a warning before a change is confirmed."""
        return _bank_lines_pointing(CompanyStore(company_path(path)), _native_guid(transaction_id))

    def inspect(self, path):
        snapshot = CompanyStore(company_path(path)).read()
        return snapshot, self.engine.inspect(snapshot.native_payload, snapshot.metadata)

    def validate(self, path, command):
        snapshot, native = self.inspect(path)
        return validate_posting(command, native.book, snapshot.closed_through)

    def post(self, path, command, *, expected_generation, actor, approved=False,
             draft_id=None, draft_revision=None, role=None):
        actor = security.resolve_actor(path, "post", actor, role=role)
        _post_authority(approved, actor, expected_generation)
        store = CompanyStore(company_path(path))
        snapshot = store.read()
        native = self.engine.inspect(snapshot.native_payload, snapshot.metadata)
        # Canonicalize and validate the request without a lock first. A receipt
        # remains retryable after generation advances or its period is closed.
        validated = validate_posting(command, native.book)
        existing = store.get_receipt(validated.command_id, validated.request_hash)
        if existing is not None:
            return existing
        if snapshot.generation != expected_generation:
            raise RevisionConflict("Company changed; reload and validate again.")
        validated = validate_posting(command, native.book, snapshot.closed_through)
        if (draft_id is None) != (draft_revision is None):
            raise ValueError("Draft ID and revision must be provided together.")
        if draft_id is not None:
            if type(draft_revision) is not int or draft_revision < 1:
                raise ValueError("Draft revision must be a positive integer.")
            draft = store.get_draft(draft_id)
            if draft is None or draft["revision"] != draft_revision:
                raise RevisionConflict("Draft changed; reload before posting.")
            # A caller cannot consume an unrelated draft with this posting.
            from_draft = validate_posting(command_from_dict(draft["payload"]), native.book)
            if from_draft.request_hash != validated.request_hash:
                raise RevisionConflict("Approved posting does not match this draft revision.")
        result = self.engine.post(snapshot.native_payload, snapshot.metadata, validated)
        if result.transaction_id is None or not UUID(result.transaction_id).int:
            raise ValueError("Native worker did not return a transaction identity.")
        if result.book.company_id != snapshot.metadata["company_id"]:
            raise ValueError("Native worker returned a different company.")
        return store.publish(expected_generation=expected_generation,
                             command_id=validated.command_id, request_hash=validated.request_hash,
                             native_payload=result.native_payload,
                             native_transaction_id=result.transaction_id, actor=actor.strip(),
                             posted_on=validated.posted_on,
                             draft_id=draft_id, draft_revision=draft_revision)

def list_companies(directory):
    folder = Path(directory)
    if not folder.is_dir():
        raise FileNotFoundError(folder)
    companies = []
    for path in sorted(folder.iterdir(), key=lambda p: p.name.casefold()):
        if path.is_file() and path.suffix.lower() == ".aera":
            try:
                snapshot = CompanyStore(company_path(path)).read()
                companies.append({"path": str(path.absolute()), "metadata": snapshot.metadata,
                                  "generation": snapshot.generation,
                                  "closed_through": snapshot.closed_through.isoformat()
                                  if snapshot.closed_through else None})
            except (OSError, ValueError, sqlite3.Error) as error:
                companies.append({"path": str(path.absolute()), "error": str(error)})
    return companies
