"""Attachments saved in the company file (records group "attachments").

Each record keeps the file name, SHA-256, size and base64 content. Adding checks the file name,
size and duplicate content per transaction. Reading re-verifies the SHA-256 before returning bytes.
"""
import base64
import hashlib
from datetime import datetime, timezone
import uuid

from aera import security
from aera.attachments import AttachmentError
from aera.company_records import load_state, update_group

AttachmentStoreError = AttachmentError
MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024
MAX_TOTAL_BYTES = 50 * 1024 * 1024
GROUP = "attachments"


def _safe_file_name(file_name):
    if (not isinstance(file_name, str) or not file_name or file_name != file_name.strip()
            or "/" in file_name or "\\" in file_name or ".." in file_name or len(file_name) > 200):
        raise AttachmentError(f"unsafe attachment file name {file_name!r}")


def _rows(store):
    rows = load_state(store).get(GROUP) or []
    return list(rows) if isinstance(rows, list) else []


def _total_size(rows):
    return sum(int(r.get("size", 0)) for r in rows)


def _public(record):
    return {key: record[key] for key in ("attachment_id", "transaction_id", "file_name", "sha256",
                                         "size", "added_by", "added_at") if key in record}


def list_attachments(store, transaction_id=None):
    """Attachment metadata (no content), optionally for one transaction."""
    rows = _rows(store)
    if transaction_id is not None:
        rows = [r for r in rows if r.get("transaction_id") == transaction_id]
    return [_public(row) for row in rows]


def add_attachment(store, transaction_id, file_name, data, *, attachment_id=None, added_by=""):
    security.permit(store.path, "records")
    if not isinstance(transaction_id, str) or not transaction_id.strip():
        raise AttachmentError("An attachment needs a transaction id.")
    _safe_file_name(file_name)
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise AttachmentError("attachment content is empty")
    if len(data) > MAX_ATTACHMENT_BYTES:
        raise AttachmentError(f"attachment is larger than {MAX_ATTACHMENT_BYTES} bytes")
    digest = hashlib.sha256(bytes(data)).hexdigest()
    identifier = attachment_id or uuid.uuid4().hex

    def mutate(current):
        rows = list(current) if isinstance(current, list) else []
        if any(r.get("attachment_id") == identifier for r in rows):
            raise AttachmentError(f"attachment id {identifier!r} already used")
        if any(r.get("transaction_id") == transaction_id and r.get("sha256") == digest for r in rows):
            raise AttachmentError("identical content is already attached to this transaction")
        if _total_size(rows) + len(data) > MAX_TOTAL_BYTES:
            raise AttachmentError("attachments in this company would exceed the total size limit")
        record = {"attachment_id": identifier, "transaction_id": transaction_id, "file_name": file_name,
                  "sha256": digest, "size": len(data),
                  "content_b64": base64.b64encode(bytes(data)).decode("ascii"),
                  "added_by": str(added_by or ""), "added_at": datetime.now(timezone.utc).isoformat()}
        rows.append(record)
        return rows, _public(record)

    return update_group(store, GROUP, list, mutate)


def read_attachment(store, attachment_id):
    """Return (metadata, bytes). Refuses a missing record or a hash mismatch."""
    record = next((r for r in _rows(store) if r.get("attachment_id") == attachment_id), None)
    if record is None:
        raise AttachmentError(f"unknown attachment {attachment_id!r}")
    try:
        data = base64.b64decode(record["content_b64"].encode("ascii"), validate=True)
    except (KeyError, ValueError):
        raise AttachmentError("attachment content is damaged") from None
    if len(data) != record["size"] or hashlib.sha256(data).hexdigest() != record["sha256"]:
        raise AttachmentError("attachment content does not match its stored hash")
    return _public(record), data


def delete_attachment(store, attachment_id):
    security.permit(store.path, "delete")  # a source document: managers and administrators only

    def mutate(current):
        rows = list(current) if isinstance(current, list) else []
        if not any(r.get("attachment_id") == attachment_id for r in rows):
            raise AttachmentError(f"unknown attachment {attachment_id!r}")
        return [r for r in rows if r.get("attachment_id") != attachment_id], None

    return update_group(store, GROUP, list, mutate)


def verify_all(store):
    """Verify every saved attachment; raise AttachmentError on the first damaged record."""
    for record in _rows(store):
        read_attachment(store, record["attachment_id"])
    return len(_rows(store))
