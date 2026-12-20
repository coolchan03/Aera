"""Attachments saved inside the company file (records group "attachments").

Bytes are stored base64-encoded next to their file name, size and SHA-256. The hash and size are
checked on every read, so a changed byte is refused instead of returned. Files stay in the company
file: nothing is linked, uploaded or written outside it.

Transaction attachments use the transaction command id as the key, as before. Other source
records use "invoice:<id>", "bill:<id>", "expense:<id>", "payroll:<run id>" or
"check:<book id>:<number>".
"""
import base64
import binascii
import hashlib

from aera.attachments import (Attachment, AttachmentAccessError, AttachmentError, AttachmentSet,
                             ENTITY_KINDS, REMOVE_ROLES)
from aera.company_records import load_state, update_group

MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024
MAX_PER_TRANSACTION = 50
_GROUP = "attachments"


def _entry(raw):
    required = ("attachment_id", "file_name", "sha256", "size", "data")
    if not isinstance(raw, dict) or any(k not in raw for k in required):
        raise AttachmentError("saved attachment record is incomplete")
    return raw


def _content(raw):
    entry = _entry(raw)
    try:
        data = base64.b64decode(entry["data"], validate=True)
    except (binascii.Error, ValueError):
        raise AttachmentError(f"attachment {entry['attachment_id']!r} has damaged content") from None
    if len(data) != entry["size"] or hashlib.sha256(data).hexdigest() != entry["sha256"]:
        raise AttachmentError(f"attachment {entry['attachment_id']!r} failed its SHA-256 check")
    return data


def _metadata(entry):
    return {"attachment_id": entry["attachment_id"], "file_name": entry["file_name"],
            "sha256": entry["sha256"], "size": entry["size"]}


def _saved_set(record_key, entries):
    """Build the validated AttachmentSet for one record key and check every saved byte."""
    aset = AttachmentSet(record_key)
    for entry in entries:
        data = _content(entry)
        aset = aset.add(entry["attachment_id"], entry["file_name"], data)
    return aset


def entity_key(entity_kind, entity_id):
    """Stored key for one attachment owner. Transaction ids keep their old bare form."""
    if entity_kind not in ENTITY_KINDS:
        raise AttachmentError(f"attachment owner kind must be one of {ENTITY_KINDS}")
    if not isinstance(entity_id, str) or not entity_id.strip() or len(entity_id) > 128:
        raise AttachmentError("an attachment owner id of at most 128 characters is required")
    entity_id = entity_id.strip()
    if entity_kind == "transaction":
        return entity_id
    return f"{entity_kind}:{entity_id}"


def _exists(store, entity_kind, entity_id):
    if entity_kind == "transaction":
        from aera.postings import read_postings
        return entity_id in {p["command_id"] for p in read_postings(store)}
    state = load_state(store)
    if entity_kind in ("invoice", "bill"):
        book = state.get("receivables")
        if book is None:
            return False
        data = book.to_dict() if hasattr(book, "to_dict") else book
        documents = data.get("documents", []) if isinstance(data, dict) else []
        wanted = "AR" if entity_kind == "invoice" else "AP"
        return any(isinstance(d, dict) and d.get("id") == entity_id and d.get("kind") == wanted
                   for d in documents)
    if entity_kind == "expense":
        group = state.get("purchases")
        if hasattr(group, "to_dict"):
            group = group.to_dict()
        expenses = group.get("expenses", []) if isinstance(group, dict) else []
        return any(isinstance(item, dict) and item.get("expense_id") == entity_id
                   for item in expenses)
    if entity_kind == "payroll":
        for run in state.get("pay_runs", ()) or ():
            if isinstance(run, dict):
                if run.get("run_id") == entity_id or run.get("id") == entity_id:
                    return True
            elif getattr(run, "run_id", None) == entity_id:
                return True
        return False
    if entity_kind == "check":
        group = state.get("check_books", {})
        if not isinstance(group, dict):
            return False
        books = group.get("books", {})
        if not isinstance(books, dict) or ":" not in entity_id:
            return False
        book_id, number_text = entity_id.rsplit(":", 1)
        if not number_text.isdigit():
            return False
        record = books.get(book_id)
        if not isinstance(record, dict):
            return False
        book = record.get("book")
        register = book.get("register") if isinstance(book, dict) else None
        checks = register.get("checks") if isinstance(register, dict) else None
        if not isinstance(checks, list):
            return False
        return any(isinstance(c, dict) and c.get("number") == int(number_text) for c in checks)
    return False


def list_attachments(store):
    """All saved attachments as {record_key: tuple of metadata dicts}, verified."""
    group = load_state(store).get(_GROUP, {})
    if not isinstance(group, dict):
        raise AttachmentError("saved attachment group has an unexpected shape")
    out = {}
    for record_key, entries in group.items():
        if not isinstance(entries, list):
            raise AttachmentError("saved attachment list has an unexpected shape")
        _saved_set(record_key, entries)
        out[record_key] = tuple(_metadata(entry) for entry in entries)
    return out


def attachments_for_entity(store, entity_kind, entity_id):
    """Metadata for one transaction, invoice, bill, payroll run or check. Empty when none."""
    key = entity_key(entity_kind, entity_id)
    return list_attachments(store).get(key, ())


def attachments_for(store, transaction_id):
    """Metadata for one transaction's attachments, verified. Empty when there are none."""
    if not isinstance(transaction_id, str) or not transaction_id:
        raise AttachmentError("a transaction id is required")
    return list_attachments(store).get(transaction_id, ())


def _add(store, entity_kind, entity_id, attachment_id, file_name, data):
    key = entity_key(entity_kind, entity_id)
    if not _exists(store, entity_kind, entity_id.strip()):
        raise AttachmentError(f"{entity_kind} {entity_id.strip()!r} is not saved in this company")
    if not isinstance(data, bytes):
        raise AttachmentError("attachment content must be bytes")
    if len(data) > MAX_ATTACHMENT_BYTES:
        raise AttachmentError("attachment is larger than the 10 MB limit")
    if not isinstance(attachment_id, str) or not attachment_id.strip() or len(attachment_id) > 128:
        raise AttachmentError("an attachment id of at most 128 characters is required")

    def mutate(group):
        if not isinstance(group, dict):
            raise AttachmentError("saved attachment group has an unexpected shape")
        current = list(group.get(key, []))
        if len(current) >= MAX_PER_TRANSACTION:
            raise AttachmentError(f"a record can hold at most {MAX_PER_TRANSACTION} attachments")
        aset = AttachmentSet(key)
        for entry in current:
            aset = aset.add(entry["attachment_id"], entry["file_name"], _content(entry))
        aset = aset.add(attachment_id, file_name, data)  # rejects reused id, duplicate content, unsafe names
        digest = hashlib.sha256(data).hexdigest()
        new_entry = {"attachment_id": attachment_id, "file_name": file_name, "sha256": digest,
                     "size": len(data), "data": base64.b64encode(data).decode("ascii")}
        updated = dict(group)
        updated[key] = current + [new_entry]
        return updated, _metadata(new_entry)

    return update_group(store, _GROUP, dict, mutate)


def add_attachment(store, transaction_id, attachment_id, file_name, data):
    """Save one attachment under a saved transaction. Returns its metadata."""
    if not isinstance(transaction_id, str) or not transaction_id:
        raise AttachmentError("a transaction id is required")
    return _add(store, "transaction", transaction_id, attachment_id, file_name, data)


def add_attachment_for(store, entity_kind, entity_id, attachment_id, file_name, data):
    """Save one attachment under any supported saved record kind."""
    return _add(store, entity_kind, entity_id, attachment_id, file_name, data)


def _get(store, key, attachment_id, label):
    group = load_state(store).get(_GROUP, {})
    entries = group.get(key) if isinstance(group, dict) else None
    if not isinstance(entries, list):
        raise AttachmentError(f"no attachment {attachment_id!r} on {label}")
    match = next((e for e in entries if isinstance(e, dict) and e.get("attachment_id") == attachment_id), None)
    if match is None:
        raise AttachmentError(f"no attachment {attachment_id!r} on {label}")
    aset = _saved_set(key, entries)
    data = _content(match)
    if not aset.verify(attachment_id, data):
        raise AttachmentError(f"attachment {attachment_id!r} failed its SHA-256 check")
    return data


def get_attachment(store, transaction_id, attachment_id):
    """Return the verified bytes of one attachment on a saved transaction."""
    return _get(store, transaction_id, attachment_id, f"transaction {transaction_id!r}")


def get_attachment_for(store, entity_kind, entity_id, attachment_id):
    """Return the verified bytes of one attachment on any supported saved record."""
    key = entity_key(entity_kind, entity_id)
    return _get(store, key, attachment_id, f"{entity_kind} {entity_id.strip()!r}")


def _check_remove_role(role):
    if role not in REMOVE_ROLES:
        raise AttachmentAccessError(
            f"role {role!r} may not remove attachments; allowed roles: {', '.join(REMOVE_ROLES)}")


def _remove(store, key, attachment_id, label):
    def mutate(group):
        if not isinstance(group, dict) or key not in group:
            raise AttachmentError(f"no attachment {attachment_id!r} on {label}")
        entries = list(group[key])
        match = next((e for e in entries if isinstance(e, dict) and e.get("attachment_id") == attachment_id), None)
        if match is None:
            raise AttachmentError(f"no attachment {attachment_id!r} on {label}")
        remaining = [e for e in entries if e is not match]
        updated = dict(group)
        if remaining:
            updated[key] = remaining
        else:
            del updated[key]
        return updated, _metadata(match)

    return update_group(store, _GROUP, dict, mutate)


def remove_attachment(store, transaction_id, attachment_id, role=None):
    """Remove one transaction attachment. When a role is given it must be allowed to remove."""
    if role is not None:
        _check_remove_role(role)
    return _remove(store, transaction_id, attachment_id, f"transaction {transaction_id!r}")


def remove_attachment_for(store, entity_kind, entity_id, attachment_id, role):
    """Role-gated remove for any supported saved record. Refuses before changing any bytes."""
    _check_remove_role(role)
    key = entity_key(entity_kind, entity_id)
    return _remove(store, key, attachment_id, f"{entity_kind} {entity_id.strip()!r}")
