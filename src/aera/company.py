"""Company workflows sharing one validation and native publication boundary."""
from dataclasses import asdict, dataclass
from pathlib import Path
import re
import sqlite3
from uuid import UUID, uuid4

from datetime import date
from decimal import Decimal, InvalidOperation
import hashlib
import json

from .account_changes import account_identity, create_spec, update_changes
from .reconciliation import Item, reconcile as reconcile_statement
from .chart_records import save_chart
from .models import PostingCommand, SplitInput
from .storage import CompanyStore, RevisionConflict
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
               fiscal_year_start_month=1):
        path = company_path(path)
        if path.exists():
            raise FileExistsError(path)
        if not path.parent.is_dir():
            raise FileNotFoundError(path.parent)
        profile = validate_profile(name, template, currency, fiscal_year_start_month)
        native = self.engine.create(profile, TEMPLATES[template])
        if native.book.company_id != profile.company_id or native.book.currency != profile.currency:
            raise ValueError("Native company identity does not match the requested profile.")
        metadata = asdict(profile)
        metadata.update({"security": "plaintext-development",
                         "native_engine": native.details.get("runtime", {"name": "GnuCash"})})
        store = CompanyStore.create(path, metadata, native.native_payload)
        if native.details.get("accounts"):
            # Account types and cash accounts are saved from the native chart so reports can read them.
            save_chart(store, native.details["accounts"])
        return store

    def create_account(self, path, *, command_id, name, account_type, parent_id, code="",
                       description="", placeholder=False, expected_generation, actor, approved=False):
        spec = create_spec(name, account_type=account_type, parent_id=parent_id, code=code,
                           description=description, placeholder=placeholder)
        return self._account_change(path, command_id, "create", spec, None,
                                    expected_generation, actor, approved)

    def update_account(self, path, *, command_id, account_id, changes, expected_generation, actor,
                       approved=False):
        account_id = account_identity(account_id)
        checked = update_changes(changes)
        return self._account_change(path, command_id, "update", checked, account_id,
                                    expected_generation, actor, approved)

    def _account_change(self, path, command_id, action, body, account_id, expected_generation, actor, approved):
        """Create or edit one account through the native engine. Idempotent by command id. The request
        hash covers the full request, so a reused command id with other content is a conflict."""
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
        else:
            if account_id not in accounts or accounts[account_id]["type"] == "ROOT":
                raise ValueError("The account to edit is not in this company.")
            if "code" in body and body["code"] and any(
                    a["code"] == body["code"] and a["id"] != account_id for a in accounts.values()):
                raise ValueError("An account with this code already exists.")
            result = self.engine.update_account(snapshot.native_payload, snapshot.metadata, account_id, body)
            action_name = "account.updated"
            target = account_id
        if result.book.company_id != snapshot.metadata["company_id"]:
            raise ValueError("Native worker returned a different company.")
        if action == "create" and result.account_id in accounts:
            raise ValueError("Native worker reused an existing account identity.")
        # Every account other than the target must be unchanged by the native operation.
        after = {a["id"]: a for a in result.details["accounts"]}
        for key, old in accounts.items():
            if key != target and after.get(key) != old:
                raise ValueError("Native account change altered another account; publication refused.")
        published = store.publish_account_change(
            expected_generation=expected_generation, command_id=command_id, request_hash=request_hash,
            native_payload=result.native_payload, account_id=target, actor=actor.strip(),
            action=action_name)
        save_chart(store, result.details["accounts"])
        return published

    def reconcile_splits(self, path, *, command_id, account_id, split_ids, statement_date, beginning, ending,
                         expected_generation, actor, approved=False):
        """Mark the named splits of one native account as reconciled on statement_date. Refused unless the
        statement ties exactly (aera.reconciliation.reconcile). Idempotent by command ID: a retry with the same
        content returns the existing receipt; the same ID with other content is a conflict."""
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

    def inspect(self, path):
        snapshot = CompanyStore(company_path(path)).read()
        return snapshot, self.engine.inspect(snapshot.native_payload, snapshot.metadata)

    def validate(self, path, command):
        snapshot, native = self.inspect(path)
        return validate_posting(command, native.book, snapshot.closed_through)

    def post(self, path, command, *, expected_generation, actor, approved=False,
             draft_id=None, draft_revision=None):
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
