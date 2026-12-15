"""Content-addressed source attachment metadata."""
from dataclasses import dataclass
import base64
import hashlib
import json
import os
from pathlib import Path
import tempfile
from types import MappingProxyType
from uuid import uuid4

from .backup_security import BackupError, decrypt_company_file, encrypt_company_file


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


class EncryptedAttachmentStore:
    """Atomically persist one company's attachment index and bytes as an encrypted envelope."""

    def __init__(self, path, password, company_id):
        if not isinstance(path, (str, Path)):
            raise AttachmentError("Encrypted attachment path is required.")
        if not isinstance(company_id, str) or not company_id.strip():
            raise AttachmentError("Encrypted attachment storage requires a company identity.")
        self.path = Path(path).absolute()
        self.company_id = company_id.strip()
        self._context = self.company_id.encode("utf-8")
        if len(self._context) > 255:
            raise AttachmentError("Company identity is too large for attachment encryption context.")
        self._password = password
        try:
            # Validate password strength before opening or creating persisted data.
            encrypt_company_file(b"attachment-store-key-check", password, self._context)
        except BackupError as error:
            raise AttachmentError("A valid company encryption password is required.") from error

    def load(self):
        if not self.path.exists():
            return ()
        try:
            plaintext = decrypt_company_file(self.path.read_bytes(), self._password, self._context)
            payload = json.loads(plaintext.decode("utf-8"))
            if not isinstance(payload, dict) or set(payload) != {"version", "attachments"} or \
                    payload["version"] != 1 or not isinstance(payload["attachments"], list):
                raise ValueError
            records = []
            for row in payload["attachments"]:
                if not isinstance(row, dict) or set(row) != {
                        "attachment_id", "kind", "name", "content_hash", "transaction_id",
                        "company_id", "content"}:
                    raise ValueError
                content = base64.b64decode(row["content"], validate=True)
                item = Attachment(row["attachment_id"], row["kind"], row["name"],
                                  row["content_hash"], row["transaction_id"], row["company_id"])
                if (any(not isinstance(getattr(item, field), str) or not getattr(item, field).strip()
                        for field in ("attachment_id", "kind", "name", "content_hash", "transaction_id")) or
                        not content or item.company_id != self.company_id or
                        hashlib.sha256(content).hexdigest() != item.content_hash):
                    raise ValueError
                records.append((item, content))
            if len({item.attachment_id for item, _ in records}) != len(records) or \
                    len({item.content_hash for item, _ in records}) != len(records):
                raise ValueError
            return tuple(records)
        except (OSError, UnicodeError, json.JSONDecodeError, ValueError, TypeError, BackupError) as error:
            raise AttachmentError("Encrypted attachment store failed authentication or integrity checks.") from error

    def save(self, items, content, *, no_overwrite=False):
        if type(no_overwrite) is not bool:
            raise AttachmentError("Attachment overwrite option must be boolean.")
        rows = []
        for item in sorted(items.values(), key=lambda value: value.attachment_id):
            raw = content.get(item.attachment_id)
            if (not isinstance(raw, bytes) or not raw or item.company_id != self.company_id or
                    hashlib.sha256(raw).hexdigest() != item.content_hash):
                raise AttachmentError("Attachment content failed store integrity validation.")
            rows.append({"attachment_id": item.attachment_id, "kind": item.kind,
                         "name": item.name, "content_hash": item.content_hash,
                         "transaction_id": item.transaction_id, "company_id": item.company_id,
                         "content": base64.b64encode(raw).decode("ascii")})
        payload = json.dumps({"version": 1, "attachments": rows}, ensure_ascii=False,
                             allow_nan=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        try:
            envelope = encrypt_company_file(payload, self._password, self._context)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            descriptor, staged_name = tempfile.mkstemp(prefix=".aera-attachments-",
                                                         suffix=".encrypted", dir=self.path.parent)
            staged = Path(staged_name)
            try:
                os.chmod(staged, 0o600)
                with os.fdopen(descriptor, "wb") as stream:
                    stream.write(envelope)
                    stream.flush()
                    os.fsync(stream.fileno())
                if no_overwrite:
                    if os.name == "nt":
                        os.rename(staged, self.path)
                    else:
                        os.link(staged, self.path)
                        try:
                            staged.unlink()
                        except FileNotFoundError:
                            pass
                else:
                    os.replace(staged, self.path)
            except BaseException:
                try:
                    staged.unlink()
                except FileNotFoundError:
                    pass
                raise
        except (OSError, BackupError) as error:
            raise AttachmentError("Encrypted attachment data could not be saved.") from error

    def rotate_key(self, old_password, new_password):
        try:
            plaintext = decrypt_company_file(self.path.read_bytes(), old_password, self._context)
            replacement = encrypt_company_file(plaintext, new_password, self._context)
        except (OSError, BackupError) as error:
            raise AttachmentError("Attachment key rotation could not authenticate the current store.") from error
        previous = self._password
        try:
            # Load under the old key before replacing an authenticated but malformed store.
            self.load()
            encrypt_company_file(b"attachment-store-key-check", new_password, self._context)
            descriptor, staged_name = tempfile.mkstemp(prefix=".aera-attachments-",
                                                         suffix=".rotated", dir=self.path.parent)
            staged = Path(staged_name)
            try:
                os.chmod(staged, 0o600)
                with os.fdopen(descriptor, "wb") as stream:
                    stream.write(replacement)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(staged, self.path)
                self._password = new_password
            except BaseException:
                try:
                    staged.unlink()
                except FileNotFoundError:
                    pass
                raise
        except Exception as error:
            self._password = previous
            if isinstance(error, AttachmentError):
                raise
            raise AttachmentError("Attachment key rotation could not be committed.") from error


class AttachmentBook:
    def __init__(self, *, store=None):
        if store is not None and not isinstance(store, EncryptedAttachmentStore):
            raise AttachmentError("Attachment storage must use EncryptedAttachmentStore.")
        self._store = store
        self._items = {}
        self._hashes = set()
        self._content = {}
        if store is not None:
            try:
                for item, content in store.load():
                    key = (item.company_id, item.content_hash)
                    self._items[item.attachment_id] = item
                    self._hashes.add(key)
                    self._content[item.attachment_id] = content
            except AttachmentError:
                raise

    def _persist(self):
        if self._store is not None:
            self._store.save(self._items, self._content)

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
        if company_id is None and self._store is not None:
            company_id = self._store.company_id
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

    @classmethod
    def restore_export(cls, exported, store, *, permissions=None, company_id=None):
        """Restore a verified attachment export into a fresh encrypted company store."""
        if not isinstance(store, EncryptedAttachmentStore):
            raise AttachmentError("Attachment restore requires an encrypted company store.")
        scope = cls._company_key(company_id) or store.company_id
        if scope != store.company_id:
            raise AttachmentError("Attachment restore scope does not match its encrypted store.")
        if not isinstance(exported, (tuple, list)):
            raise AttachmentError("Attachment export must be a sequence.")
        if store.path.exists():
            raise AttachmentError("Attachment restore refuses to overwrite an existing store.")
        book = cls(store=store)
        for row in exported:
            if not isinstance(row, dict) and not isinstance(row, MappingProxyType):
                raise AttachmentError("Attachment export record is invalid.")
            required = {"attachment_id", "kind", "name", "content_hash",
                        "transaction_id", "company_id", "content"}
            if set(row) != required or row["company_id"] != scope:
                raise AttachmentError("Attachment export company scope or fields are invalid.")
            if permissions is not None:
                permissions.authorize("add_attachment", company_id=scope)
            values = (row["attachment_id"], row["kind"], row["name"],
                      row["content_hash"], row["transaction_id"])
            if any(not isinstance(value, str) or not value.strip() for value in values):
                raise AttachmentError("Attachment export metadata is incomplete.")
            content = row["content"]
            if (not isinstance(content, bytes) or not content or
                    hashlib.sha256(content).hexdigest() != row["content_hash"]):
                raise AttachmentError("Attachment export content hash does not match.")
            item = Attachment(row["attachment_id"], row["kind"].strip(), row["name"].strip(),
                              row["content_hash"], row["transaction_id"].strip(), scope)
            key = (scope, item.content_hash)
            if item.attachment_id in book._items or key in book._hashes:
                raise AttachmentError("Attachment export contains duplicate IDs or content.")
            book._items[item.attachment_id] = item
            book._hashes.add(key)
            book._content[item.attachment_id] = content
        store.save(book._items, book._content, no_overwrite=True)
        return book

    def add(self, kind, name, content, transaction_id, *, permissions=None, company_id=None,
            _persist=True):
        company_id = self._company_key(company_id)
        if company_id is None and self._store is not None:
            company_id = self._store.company_id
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
        if _persist:
            try:
                self._persist()
            except Exception:
                self._items.pop(item.attachment_id, None)
                self._content.pop(item.attachment_id, None)
                self._hashes.discard(hash_key)
                raise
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
                                      company_id=company_id, _persist=False))
            self._persist()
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
