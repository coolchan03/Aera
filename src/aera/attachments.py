"""Content-addressed source attachment metadata."""
from dataclasses import dataclass
import hashlib
from uuid import uuid4


class AttachmentError(ValueError):
    pass


@dataclass(frozen=True)
class Attachment:
    attachment_id: str
    kind: str
    name: str
    content_hash: str
    transaction_id: str


class AttachmentBook:
    def __init__(self):
        self._items = {}
        self._hashes = set()

    @property
    def attachments(self):
        return tuple(self._items.values())

    def list(self, *, permissions=None, company_id=None):
        if permissions is not None:
            if company_id is None:
                permissions.authorize("view_attachments")
            else:
                permissions.authorize("view_attachments", company_id=company_id)
        return tuple(sorted(self._items.values(), key=lambda item: item.attachment_id))

    def add(self, kind, name, content, transaction_id, *, permissions=None, company_id=None):
        if permissions is not None:
            if company_id is None:
                permissions.authorize("add_attachment")
            else:
                permissions.authorize("add_attachment", company_id=company_id)
        if not isinstance(kind, str) or not kind.strip() or not isinstance(name, str) or not name.strip():
            raise AttachmentError("Attachment kind and name are required.")
        if not isinstance(content, bytes) or not content:
            raise AttachmentError("Attachment content must be nonempty bytes.")
        if not isinstance(transaction_id, str) or not transaction_id.strip():
            raise AttachmentError("Transaction ID is required.")
        digest = hashlib.sha256(content).hexdigest()
        if digest in self._hashes:
            raise AttachmentError("Attachment content was already recorded.")
        item = Attachment(str(uuid4()), kind.strip(), name.strip(), digest, transaction_id.strip())
        self._items[item.attachment_id] = item
        self._hashes.add(digest)
        return item

    def for_transaction(self, transaction_id, *, permissions=None, company_id=None):
        if permissions is not None:
            if company_id is None:
                permissions.authorize("view_attachments")
            else:
                permissions.authorize("view_attachments", company_id=company_id)
        if not isinstance(transaction_id, str) or not transaction_id.strip():
            raise AttachmentError("Transaction ID is required.")
        key = transaction_id.strip()
        return tuple(sorted((item for item in self._items.values()
                             if item.transaction_id == key),
                           key=lambda item: item.attachment_id))
