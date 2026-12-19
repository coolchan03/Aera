"""Attachments saved inside the company file (records group "attachments").

Bytes are stored base64-encoded next to their file name, size and SHA-256. The hash and size are
checked on every read, so a changed byte is refused instead of returned. Files stay in the company
file: nothing is linked, uploaded or written outside it.
"""
import base64
import binascii
import hashlib

from aera.attachments import Attachment, AttachmentError, AttachmentSet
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


def _saved_set(transaction_id, entries):
    """Build the validated AttachmentSet for one transaction and check every saved byte."""
    aset = AttachmentSet(transaction_id)
    for entry in entries:
        data = _content(entry)
        aset = aset.add(entry["attachment_id"], entry["file_name"], data)
    return aset


def list_attachments(store):
    """All saved attachments as {transaction_id: tuple of metadata dicts}, verified."""
    group = load_state(store).get(_GROUP, {})
    if not isinstance(group, dict):
        raise AttachmentError("saved attachment group has an unexpected shape")
    out = {}
    for transaction_id, entries in group.items():
        if not isinstance(entries, list):
            raise AttachmentError("saved attachment list has an unexpected shape")
        _saved_set(transaction_id, entries)
        out[transaction_id] = tuple(_metadata(entry) for entry in entries)
    return out


def attachments_for(store, transaction_id):
    """Metadata for one transaction's attachments, verified. Empty when there are none."""
    if not isinstance(transaction_id, str) or not transaction_id:
        raise AttachmentError("a transaction id is required")
    return list_attachments(store).get(transaction_id, ())


def add_attachment(store, transaction_id, attachment_id, file_name, data):
    """Save one attachment under a saved transaction. Returns its metadata."""
    from aera.postings import read_postings
    if not isinstance(transaction_id, str) or not transaction_id:
        raise AttachmentError("a transaction id is required")
    known = {p["command_id"] for p in read_postings(store)}
    if transaction_id not in known:
        raise AttachmentError(f"transaction {transaction_id!r} is not saved in this company")
    if not isinstance(data, bytes):
        raise AttachmentError("attachment content must be bytes")
    if len(data) > MAX_ATTACHMENT_BYTES:
        raise AttachmentError("attachment is larger than the 10 MB limit")
    if not isinstance(attachment_id, str) or not attachment_id.strip() or len(attachment_id) > 128:
        raise AttachmentError("an attachment id of at most 128 characters is required")

    def mutate(group):
        if not isinstance(group, dict):
            raise AttachmentError("saved attachment group has an unexpected shape")
        current = list(group.get(transaction_id, []))
        if len(current) >= MAX_PER_TRANSACTION:
            raise AttachmentError(f"a transaction can hold at most {MAX_PER_TRANSACTION} attachments")
        aset = AttachmentSet(transaction_id)
        for entry in current:
            aset = aset.add(entry["attachment_id"], entry["file_name"], _content(entry))
        aset = aset.add(attachment_id, file_name, data)  # rejects reused id, duplicate content, unsafe names
        digest = hashlib.sha256(data).hexdigest()
        new_entry = {"attachment_id": attachment_id, "file_name": file_name, "sha256": digest,
                     "size": len(data), "data": base64.b64encode(data).decode("ascii")}
        updated = dict(group)
        updated[transaction_id] = current + [new_entry]
        return updated, _metadata(new_entry)

    return update_group(store, _GROUP, dict, mutate)


def get_attachment(store, transaction_id, attachment_id):
    """Return the verified bytes of one attachment."""
    group = load_state(store).get(_GROUP, {})
    entries = group.get(transaction_id) if isinstance(group, dict) else None
    if not isinstance(entries, list):
        raise AttachmentError(f"no attachment {attachment_id!r} on transaction {transaction_id!r}")
    match = next((e for e in entries if isinstance(e, dict) and e.get("attachment_id") == attachment_id), None)
    if match is None:
        raise AttachmentError(f"no attachment {attachment_id!r} on transaction {transaction_id!r}")
    aset = _saved_set(transaction_id, entries)
    data = _content(match)
    if not aset.verify(attachment_id, data):
        raise AttachmentError(f"attachment {attachment_id!r} failed its SHA-256 check")
    return data


def remove_attachment(store, transaction_id, attachment_id):
    """Remove one attachment. Returns its metadata; raises when it does not exist."""

    def mutate(group):
        if not isinstance(group, dict) or transaction_id not in group:
            raise AttachmentError(f"no attachment {attachment_id!r} on transaction {transaction_id!r}")
        entries = list(group[transaction_id])
        match = next((e for e in entries if isinstance(e, dict) and e.get("attachment_id") == attachment_id), None)
        if match is None:
            raise AttachmentError(f"no attachment {attachment_id!r} on transaction {transaction_id!r}")
        remaining = [e for e in entries if e is not match]
        updated = dict(group)
        if remaining:
            updated[transaction_id] = remaining
        else:
            del updated[transaction_id]
        return updated, _metadata(match)

    return update_group(store, _GROUP, dict, mutate)
