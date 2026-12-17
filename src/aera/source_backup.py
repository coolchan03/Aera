"""One encrypted backup of a company file and its source attachments (M18.04).

The bundle holds the company's own encrypted backup and every attachment with
its hash and the ledger transaction it supports. Restore checks access, the
bundle's manifest and every attachment's hash, restores the company without
overwriting anything, then confirms from a fresh native read of the restored
company that each attachment still points at a real ledger transaction (or a
named non-ledger source such as an AR/AP document). If any link is broken,
nothing restored is kept.
"""
import base64
import hashlib
import json
from pathlib import Path
from types import MappingProxyType
from uuid import UUID

from .attachments import AttachmentBook, AttachmentError, EncryptedAttachmentStore
from .backup_security import BackupError, backup_context, decrypt_backup, encrypt_backup
from .permissions import UserPermissions
from .storage import CompanyStore

_CONTEXT_PREFIX = b"aera-source-bundle:"


class SourceBackupError(ValueError):
    pass


def _canonical(identity):
    try:
        return str(UUID(identity))
    except (TypeError, ValueError, AttributeError):
        return identity


def _native_transaction_ids(native):
    transactions = native.details.get("transactions") if isinstance(native.details, dict) else None
    if not isinstance(transactions, (tuple, list)):
        raise SourceBackupError("The restored company's native read-back has no transaction history.")
    identities = set()
    for item in transactions:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"].strip():
            raise SourceBackupError("The restored company's transaction history is invalid.")
        identities.add(_canonical(item["id"].strip()))
    return identities


def _other_sources(other_source_ids):
    if not isinstance(other_source_ids, (tuple, list, set, frozenset)) or any(
            not isinstance(value, str) or not value.strip() for value in other_source_ids):
        raise SourceBackupError("Other source IDs must be nonempty strings.")
    return {value.strip() for value in other_source_ids}


def _link_report(attachments, ledger_ids, other_ids):
    linked, unresolved = {}, []
    for item in attachments:
        transaction = item["transaction_id"] if isinstance(item, dict) else item.transaction_id
        attachment_id = item["attachment_id"] if isinstance(item, dict) else item.attachment_id
        if _canonical(transaction) in ledger_ids:
            linked[attachment_id] = "ledger"
        elif transaction in other_ids:
            linked[attachment_id] = "other_source"
        else:
            unresolved.append(attachment_id)
    return linked, sorted(unresolved)


def verify_source_links(service, company_path, attachment_book, *, permissions,
                        encryption_password=None, other_source_ids=()):
    """Report which attachments still point at a ledger transaction or named source."""
    if not isinstance(attachment_book, AttachmentBook):
        raise SourceBackupError("An attachment book is required.")
    if not isinstance(permissions, UserPermissions):
        raise SourceBackupError("Source-link checks require the user's permissions.")
    snapshot, native = service.inspect(company_path, encryption_password=encryption_password,
                                       permissions=permissions)
    company_id = snapshot.metadata["company_id"]
    items = attachment_book.list(permissions=permissions, company_id=company_id)
    linked, unresolved = _link_report(items, _native_transaction_ids(native),
                                      _other_sources(other_source_ids))
    return MappingProxyType({"company_id": company_id, "generation": snapshot.generation,
                             "attachments": len(items),
                             "linked": MappingProxyType(linked),
                             "unresolved": tuple(unresolved),
                             "tied": not unresolved})


def create_source_backup(company_path, attachment_book, password, *, permissions,
                         encryption_password=None):
    """Return one encrypted bundle of the company backup and its attachments."""
    if not isinstance(permissions, UserPermissions):
        raise SourceBackupError("A source backup requires the user's permissions.")
    if not isinstance(attachment_book, AttachmentBook):
        raise SourceBackupError("An attachment book is required.")
    store = CompanyStore(company_path, encryption_password)
    company_id = store.read().metadata["company_id"]
    permissions.authorize("create_backup", company_id=company_id)
    exported = attachment_book.export(permissions=permissions, company_id=company_id)
    company_backup = store.create_backup(password, permissions=permissions, company_id=company_id)
    manifest = {"version": 1, "company_id": company_id,
                "company_backup_sha256": hashlib.sha256(company_backup).hexdigest(),
                "attachments": [{name: row[name] for name in (
                    "attachment_id", "kind", "name", "content_hash", "transaction_id")}
                    for row in exported]}
    bundle = {"manifest": manifest,
              "company_backup": base64.b64encode(company_backup).decode("ascii"),
              "attachments": [{**{name: row[name] for name in (
                  "attachment_id", "kind", "name", "content_hash", "transaction_id", "company_id")},
                  "content": base64.b64encode(row["content"]).decode("ascii")} for row in exported]}
    payload = json.dumps(bundle, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    try:
        return encrypt_backup(payload, password, _CONTEXT_PREFIX + company_id.encode("ascii"))
    except BackupError as error:
        raise SourceBackupError(str(error)) from error


def source_backup_company(envelope):
    """The company a bundle belongs to, read from its authenticated label."""
    try:
        context = backup_context(envelope)
    except BackupError as error:
        raise SourceBackupError("Source backup is invalid.") from error
    if not context.startswith(_CONTEXT_PREFIX):
        raise SourceBackupError("This is not a company source backup.")
    return context[len(_CONTEXT_PREFIX):].decode("ascii")


def _open_bundle(envelope, password):
    company_id = source_backup_company(envelope)
    try:
        bundle = json.loads(decrypt_backup(envelope, password,
                                           _CONTEXT_PREFIX + company_id.encode("ascii")))
    except (BackupError, UnicodeError, json.JSONDecodeError) as error:
        raise SourceBackupError("Source backup failed authentication.") from error
    try:
        manifest = bundle["manifest"]
        if (set(bundle) != {"manifest", "company_backup", "attachments"} or
                manifest.get("version") != 1 or manifest.get("company_id") != company_id):
            raise ValueError
        company_backup = base64.b64decode(bundle["company_backup"], validate=True)
        if hashlib.sha256(company_backup).hexdigest() != manifest["company_backup_sha256"]:
            raise ValueError
        rows = []
        for row in bundle["attachments"]:
            content = base64.b64decode(row["content"], validate=True)
            if row["company_id"] != company_id or hashlib.sha256(content).hexdigest() != row["content_hash"]:
                raise ValueError
            rows.append({**row, "content": content})
        listed = [{name: row[name] for name in ("attachment_id", "kind", "name", "content_hash",
                                                "transaction_id")} for row in rows]
        if listed != manifest["attachments"]:
            raise ValueError
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        raise SourceBackupError("Source backup manifest does not match its contents.") from error
    return company_id, company_backup, rows


def restore_source_backup(envelope, password, company_path, attachment_store, *, service,
                          permissions, encryption_password=None, other_source_ids=()):
    """Restore a source bundle into a new company file and attachment store.

    Nothing existing is overwritten. If an attachment's transaction is missing
    from the restored ledger (and is not one of ``other_source_ids``), or any
    later step fails, the restored company file is removed again.
    """
    if not isinstance(permissions, UserPermissions):
        raise SourceBackupError("A source restore requires the user's permissions.")
    if not isinstance(attachment_store, EncryptedAttachmentStore):
        raise SourceBackupError("Attachments restore into an encrypted attachment store.")
    others = _other_sources(other_source_ids)
    company_id = source_backup_company(envelope)
    if attachment_store.company_id != company_id:
        raise SourceBackupError("The attachment store belongs to a different company.")
    permissions.authorize("restore_backup", company_id=company_id)
    permissions.authorize("add_attachment", company_id=company_id)
    if attachment_store.path.exists():
        raise SourceBackupError("Attachment restore refuses to overwrite an existing store.")
    target = Path(company_path)
    if target.exists():
        raise SourceBackupError("Company restore refuses to overwrite an existing file.")
    company_id, company_backup, rows = _open_bundle(envelope, password)
    CompanyStore.restore_backup(target, company_backup, password, permissions=permissions,
                                company_id=company_id, encryption_password=encryption_password)
    try:
        snapshot, native = service.inspect(target, encryption_password=encryption_password,
                                           permissions=permissions)
        if snapshot.metadata.get("company_id") != company_id:
            raise SourceBackupError("Restored company does not match the backup.")
        linked, unresolved = _link_report(rows, _native_transaction_ids(native), others)
        if unresolved:
            raise SourceBackupError("Attachments point at transactions missing from the restored "
                                    f"ledger: {', '.join(unresolved)}.")
        try:
            AttachmentBook.restore_export(rows, attachment_store, permissions=permissions,
                                          company_id=company_id)
        except AttachmentError as error:
            raise SourceBackupError(str(error)) from error
    except BaseException:
        if target.exists():
            target.unlink()
        raise
    return MappingProxyType({"company_id": company_id, "generation": snapshot.generation,
                             "attachments": len(rows), "linked": MappingProxyType(linked),
                             "envelope_sha256": hashlib.sha256(envelope).hexdigest()})
