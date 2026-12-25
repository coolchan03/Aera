"""Append-only, hash-chained audit log for edits and deletes of posted transactions.

The log is the records group "audit". Each entry is written in the same SQLite transaction as the native
change it describes (see CompanyStore.publish_audited_change). Entries are never changed or removed:
check_append_only refuses any records write whose audit list is not an extension of the stored one, and
verify_chain detects any edit, removal or reordering on reload.

Entry fields: sequence, timestamp (UTC ISO-8601), actor, command_id, action ("edit" or "delete"),
transaction_id (native GUID), before, after, reason, reconciled_touched, previous_hash, entry_hash.
A snapshot is {"posted_on": "YYYY-MM-DD", "description": str,
"splits": [{"account_id": GUID, "value": decimal string, "memo": str}]}. A delete has an empty after.
Optional fields: linked_documents_broken, linked_bank_lines, and authorization. authorization records the role
and override flags a service call was checked against: {"role": str, "override_reconciled": bool,
"override_linked_documents": bool}; it is omitted on entries written before or without a role or override.
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
import re
from uuid import UUID

SCHEMA_VERSION = 1
GENESIS_HASH = "0" * 64
ACTIONS = ("edit", "delete")
ENTRY_FIELDS = ("sequence", "timestamp", "actor", "command_id", "action", "transaction_id",
                "before", "after", "reason", "reconciled_touched", "previous_hash", "entry_hash")
# Optional: entries written before linked-document overrides existed do not carry it. A change made with an
# owner override lists each invoice, bill or payment link it broke: {"key", "kind", "doc_id", "payment_id",
# "native_transaction_id"}.
OPTIONAL_FIELDS = ("linked_documents_broken", "linked_bank_lines", "authorization")
_LINK_FIELDS = ("key", "kind", "doc_id", "payment_id", "native_transaction_id")
_AUTH_FIELDS = ("role", "override_reconciled", "override_linked_documents")
# A change lists each saved bank line whose posting it changed or removed: {"provider_id", "command_id"}. The line
# itself is kept; reconciliation shows it as a change instead of refusing.
_BANK_LINE_FIELDS = ("provider_id", "command_id")
_GUID = re.compile(r"[0-9a-f]{32}\Z")
_ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\Z")
MAX_REASON = 500


class AuditError(ValueError):
    pass


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _hash_of(entry):
    unsigned = {key: value for key, value in entry.items() if key != "entry_hash"}
    return hashlib.sha256(_canonical(unsigned).encode("utf-8")).hexdigest()


def _snapshot(value, label):
    if not isinstance(value, dict):
        raise AuditError(f"{label} snapshot must be an object.")
    if not value:
        return {}
    if set(value) != {"posted_on", "description", "splits"}:
        raise AuditError(f"{label} snapshot has unexpected fields.")
    if not isinstance(value["posted_on"], str) or not _ISO_DATE.fullmatch(value["posted_on"]):
        raise AuditError(f"{label} snapshot date is invalid.")
    if not isinstance(value["description"], str):
        raise AuditError(f"{label} snapshot description is invalid.")
    if not isinstance(value["splits"], list) or not value["splits"]:
        raise AuditError(f"{label} snapshot needs splits.")
    for split in value["splits"]:
        if not isinstance(split, dict) or set(split) != {"account_id", "value", "memo"}:
            raise AuditError(f"{label} snapshot split is invalid.")
        if not isinstance(split["account_id"], str) or not _GUID.fullmatch(split["account_id"]):
            raise AuditError(f"{label} snapshot account identity is invalid.")
        if not isinstance(split["value"], str):
            raise AuditError(f"{label} snapshot value must be a decimal string.")
        try:
            Decimal(split["value"])
        except InvalidOperation:
            raise AuditError(f"{label} snapshot value must be a decimal string.") from None
        if not isinstance(split["memo"], str):
            raise AuditError(f"{label} snapshot memo is invalid.")
    return value


_REQUIRED_FIELDS = {"actor", "command_id", "action", "transaction_id", "before", "after", "reason",
                    "reconciled_touched"}


def _check_links(links):
    if not isinstance(links, list):
        raise AuditError("Linked documents must be a list.")
    for link in links:
        if not isinstance(link, dict) or set(link) != set(_LINK_FIELDS):
            raise AuditError("A linked document record has unexpected fields.")
        if not all(isinstance(link[key], str) for key in _LINK_FIELDS):
            raise AuditError("A linked document record must contain text fields.")


def _check_bank_lines(lines):
    if not isinstance(lines, list):
        raise AuditError("Linked bank lines must be a list.")
    for line in lines:
        if not isinstance(line, dict) or set(line) != set(_BANK_LINE_FIELDS):
            raise AuditError("A linked bank line record has unexpected fields.")
        if not all(isinstance(line[key], str) and line[key] for key in _BANK_LINE_FIELDS):
            raise AuditError("A linked bank line record must contain text fields.")


def _check_authorization(value):
    if not isinstance(value, dict) or set(value) != set(_AUTH_FIELDS):
        raise AuditError("Audit authorization has unexpected fields.")
    if not isinstance(value["role"], str):
        raise AuditError("Audit authorization role must be text.")
    for key in ("override_reconciled", "override_linked_documents"):
        if type(value[key]) is not bool:
            raise AuditError("Audit authorization override flags must be booleans.")


def _check_fields(fields):
    extra = set(fields) - _REQUIRED_FIELDS
    if not _REQUIRED_FIELDS <= set(fields) or not extra <= set(OPTIONAL_FIELDS):
        raise AuditError("Audit fields are incomplete or unexpected.")
    if "linked_documents_broken" in fields:
        _check_links(fields["linked_documents_broken"])
    if "linked_bank_lines" in fields:
        _check_bank_lines(fields["linked_bank_lines"])
    if "authorization" in fields:
        _check_authorization(fields["authorization"])
    if not isinstance(fields["actor"], str) or not fields["actor"].strip() or len(fields["actor"]) > 200:
        raise AuditError("An explicit actor is required.")
    try:
        if UUID(fields["command_id"]).int == 0:
            raise ValueError
    except (TypeError, ValueError, AttributeError):
        raise AuditError("Audit command ID must be a UUID.") from None
    if fields["action"] not in ACTIONS:
        raise AuditError("Audit action must be edit or delete.")
    if not isinstance(fields["transaction_id"], str) or not _GUID.fullmatch(fields["transaction_id"]):
        raise AuditError("Audit transaction ID must be a native GUID.")
    if not isinstance(fields["reason"], str) or not fields["reason"].strip() or len(fields["reason"]) > MAX_REASON:
        raise AuditError("A reason of 1 to 500 characters is required.")
    if type(fields["reconciled_touched"]) is not bool:
        raise AuditError("Reconciled-touched flag must be a boolean.")
    before = _snapshot(fields["before"], "Before")
    after = _snapshot(fields["after"], "After")
    if not before:
        raise AuditError("The before snapshot is required for every change.")
    if fields["action"] == "delete" and after:
        raise AuditError("A delete has an empty after snapshot.")
    if fields["action"] == "edit" and not after:
        raise AuditError("An edit needs an after snapshot.")


def make_entry(fields, *, sequence, previous_hash, timestamp):
    _check_fields(fields)
    entry = {"sequence": sequence, "timestamp": timestamp, "actor": fields["actor"].strip(),
             "command_id": str(UUID(fields["command_id"])), "action": fields["action"],
             "transaction_id": fields["transaction_id"], "before": fields["before"], "after": fields["after"],
             "reason": fields["reason"].strip(), "reconciled_touched": fields["reconciled_touched"],
             "previous_hash": previous_hash}
    if "linked_documents_broken" in fields:
        entry["linked_documents_broken"] = [{key: link[key] for key in _LINK_FIELDS}
                                            for link in fields["linked_documents_broken"]]
    if "linked_bank_lines" in fields:
        entry["linked_bank_lines"] = [{key: line[key] for key in _BANK_LINE_FIELDS}
                                      for line in fields["linked_bank_lines"]]
    if "authorization" in fields:
        entry["authorization"] = {key: fields["authorization"][key] for key in _AUTH_FIELDS}
    entry["entry_hash"] = _hash_of(entry)
    return entry


def verify_chain(entries):
    """Return the entries as a list if the chain is intact; otherwise raise AuditError."""
    if not isinstance(entries, list):
        raise AuditError("Audit group must be a list.")
    previous = GENESIS_HASH
    for position, entry in enumerate(entries, start=1):
        keys = set(entry) if isinstance(entry, dict) else set()
        if not isinstance(entry, dict) or not set(ENTRY_FIELDS) <= keys <= set(ENTRY_FIELDS) | set(OPTIONAL_FIELDS):
            raise AuditError("Audit entry has unexpected fields.")
        if entry["sequence"] != position:
            raise AuditError("Audit sequence is broken.")
        if entry["previous_hash"] != previous:
            raise AuditError("Audit chain link is broken.")
        if entry["entry_hash"] != _hash_of(entry):
            raise AuditError("Audit entry hash does not match its content.")
        try:
            stamp = datetime.fromisoformat(entry["timestamp"])
        except (TypeError, ValueError):
            raise AuditError("Audit timestamp is invalid.") from None
        if stamp.utcoffset() != timedelta(0):
            raise AuditError("Audit timestamp must be UTC.")
        _check_fields({key: entry[key] for key in keys & (_REQUIRED_FIELDS | set(OPTIONAL_FIELDS))})
        previous = entry["entry_hash"]
    return entries


def entries_of(records_text):
    """The verified audit list of a records document; an absent group or document is an empty log."""
    if records_text is None:
        return []
    try:
        raw = json.loads(records_text)
    except ValueError:
        raise AuditError("Records document is not valid JSON.") from None
    if not isinstance(raw, dict) or raw.get("schema_version") != SCHEMA_VERSION:
        raise AuditError("Unsupported records schema version.")
    return verify_chain(raw.get("audit", []))


def append_entry(records_text, fields, *, timestamp=None):
    """Return (new_records_text, entry). Only the audit group changes; other groups are carried through unchanged."""
    existing = entries_of(records_text)
    raw = json.loads(records_text) if records_text is not None else {"schema_version": SCHEMA_VERSION}
    stamp = timestamp or datetime.now(timezone.utc).isoformat()
    previous = existing[-1]["entry_hash"] if existing else GENESIS_HASH
    entry = make_entry(fields, sequence=len(existing) + 1, previous_hash=previous, timestamp=stamp)
    raw["audit"] = existing + [entry]
    return json.dumps(raw, sort_keys=True, separators=(",", ":"), ensure_ascii=False), entry


def check_append_only(old_records_text, new_records_text):
    """Refuse a records write unless every stored audit entry survives unchanged and in order.

    A stored document with no audit entries imposes no constraint. A stored chain that fails verification
    refuses every write (fail closed). A new document that is not a records document counts as having no
    entries, so it cannot retain the stored ones."""
    old = _stored_entries(old_records_text)
    if not old:
        return
    try:
        new = _stored_entries(new_records_text)
    except AuditError:
        new = []
    if len(new) < len(old) or new[:len(old)] != old:
        raise AuditError("Audit log is append-only: an existing entry cannot be changed or removed.")


def _stored_entries(records_text):
    if records_text is None:
        return []
    try:
        raw = json.loads(records_text)
    except ValueError:
        return []
    if not isinstance(raw, dict) or "audit" not in raw:
        return []
    return verify_chain(raw["audit"])
