"""Content-addressed source attachment metadata."""
from dataclasses import dataclass
import hashlib
from types import MappingProxyType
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
    company_id: str | None = None


class AttachmentBook:
    def __init__(self):
        self._items = {}
        self._hashes = set()
        self._content = {}

    @property
    def attachments(self):
        return tuple(self._items.values())

    @staticmethod
    def _company_key(company_id):
        if company_id is not None and (not isinstance(company_id, str) or not company_id.strip()):
            raise AttachmentError("Company ID must be nonempty when supplied.")
        return company_id.strip() if isinstance(company_id, str) else company_id

    def list(self, *, permissions=None, company_id=None):
        company_id = self._company_key(company_id)
        if permissions is not None:
            permissions.authorize("view_attachments", company_id=company_id) if company_id is not None \
                else permissions.authorize("view_attachments")
        items = self._items.values() if company_id is None else (
            item for item in self._items.values() if item.company_id == company_id)
        result = tuple(sorted(items, key=lambda item: item.attachment_id))
        if permissions is not None and company_id is None:
            for item in result:
                if item.company_id is not None:
                    permissions.authorize("view_attachments", company_id=item.company_id)
        return result

    def export(self, *, permissions=None, company_id=None):
        """Return an authorized immutable-in-practice export for backup workflows."""
        company_id = self._company_key(company_id)
        items = self.list(permissions=permissions, company_id=company_id)
        exported = []
        for item in items:
            content = self.content(item.attachment_id, permissions=permissions,
                                   company_id=company_id)
            if hashlib.sha256(content).hexdigest() != item.content_hash:
                raise AttachmentError("Attachment content hash does not match retained metadata.")
            exported.append(MappingProxyType({"attachment_id": item.attachment_id,
                                              "kind": item.kind, "name": item.name,
                                              "content_hash": item.content_hash,
                                              "transaction_id": item.transaction_id,
                                              "company_id": item.company_id,
                                              "content": content}))
        return tuple(exported)

    def add(self, kind, name, content, transaction_id, *, permissions=None, company_id=None):
        company_id = self._company_key(company_id)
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
        bound_company = company_id.strip() if company_id is not None else None
        hash_key = (bound_company, digest)
        if hash_key in self._hashes:
            raise AttachmentError("Attachment content was already recorded.")
        item = Attachment(str(uuid4()), kind.strip(), name.strip(), digest, transaction_id.strip(),
                          bound_company)
        self._items[item.attachment_id] = item
        self._content[item.attachment_id] = bytes(content)
        self._hashes.add(hash_key)
        return item

    def add_batch(self, attachments, *, permissions=None, company_id=None):
        """Add multiple attachments atomically within one company scope."""
        if not isinstance(attachments, (tuple, list)) or not attachments:
            raise AttachmentError("A nonempty attachment batch is required.")
        allowed = {"kind", "name", "content", "transaction_id"}
        original_items = dict(self._items)
        original_hashes = set(self._hashes)
        original_content = dict(self._content)
        try:
            added = []
            for values in attachments:
                if not isinstance(values, dict) or set(values) != allowed:
                    raise AttachmentError("Attachment batch fields are invalid.")
                added.append(self.add(values["kind"], values["name"], values["content"],
                                      values["transaction_id"], permissions=permissions,
                                      company_id=company_id))
        except Exception:
            self._items = original_items
            self._hashes = original_hashes
            self._content = original_content
            raise
        return tuple(added)

    def content(self, attachment_id, *, permissions=None, company_id=None):
        company_id = self._company_key(company_id)
        if permissions is not None:
            if company_id is None:
                permissions.authorize("view_attachments")
            else:
                permissions.authorize("view_attachments", company_id=company_id)
        if not isinstance(attachment_id, str) or not attachment_id.strip():
            raise AttachmentError("Attachment ID is required.")
        key = attachment_id.strip()
        if key not in self._items:
            raise AttachmentError("Attachment was not found.")
        item = self._items[key]
        if permissions is not None and company_id is None and item.company_id is not None:
            permissions.authorize("view_attachments", company_id=item.company_id)
        if company_id is not None and item.company_id != company_id:
            raise AttachmentError("Attachment is not in the requested company scope.")
        return self._content[key]

    def for_transaction(self, transaction_id, *, permissions=None, company_id=None):
        company_id = self._company_key(company_id)
        if permissions is not None:
            if company_id is None:
                permissions.authorize("view_attachments")
            else:
                permissions.authorize("view_attachments", company_id=company_id)
        if not isinstance(transaction_id, str) or not transaction_id.strip():
            raise AttachmentError("Transaction ID is required.")
        key = transaction_id.strip()
        result = tuple(sorted((item for item in self._items.values()
                             if item.transaction_id == key and
                             (company_id is None or item.company_id == company_id)),
                           key=lambda item: item.attachment_id))
        if permissions is not None and company_id is None:
            for item in result:
                if item.company_id is not None:
                    permissions.authorize("view_attachments", company_id=item.company_id)
        return result
