"""Source-record attachments with content hashes. Bytes are verified against the stored SHA-256."""
import hashlib
from dataclasses import dataclass, field


class AttachmentError(ValueError):
    pass


class AttachmentAccessError(PermissionError):
    """The acting role may not read or remove this attachment."""


REMOVE_ROLES = ("accountant", "administrator")
ENTITY_KINDS = ("transaction", "invoice", "bill", "expense", "payroll", "check")


@dataclass(frozen=True)
class Attachment:
    attachment_id: str
    file_name: str
    sha256: str
    size: int


@dataclass(frozen=True)
class AttachmentSet:
    transaction_id: str
    attachments: tuple = field(default=())

    def add(self, attachment_id, file_name, data):
        if not data:
            raise AttachmentError("attachment content is empty")
        if not file_name or file_name != file_name.strip() or "/" in file_name or "\\" in file_name or ".." in file_name:
            raise AttachmentError(f"unsafe attachment file name {file_name!r}")
        digest = hashlib.sha256(data).hexdigest()
        if any(a.attachment_id == attachment_id for a in self.attachments):
            raise AttachmentError(f"attachment id {attachment_id!r} already used")
        if any(a.sha256 == digest for a in self.attachments):
            raise AttachmentError("identical content is already attached to this transaction")
        return AttachmentSet(self.transaction_id,
                             self.attachments + (Attachment(attachment_id, file_name, digest, len(data)),))

    def verify(self, attachment_id, data):
        match = next((a for a in self.attachments if a.attachment_id == attachment_id), None)
        if match is None:
            raise AttachmentError(f"unknown attachment {attachment_id!r}")
        return len(data) == match.size and hashlib.sha256(data).hexdigest() == match.sha256
