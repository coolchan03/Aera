"""Company backup and restore for .aera files.

A backup is a timestamped folder holding one byte-exact copy of the company file (records and
native payload are tables inside that file) and a manifest with its SHA-256 and the logical
identities read from it. The copy is taken while a SQLite read lock is held, so a concurrent
commit cannot tear it, and the copy's hash must equal the source's hash under that lock.

Restore never overwrites silently: it writes a new file, and replacing an existing file needs
confirm_overwrite=True. A backup whose hash, manifest or envelope does not verify is refused.
"""
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
import shutil
import sqlite3
from uuid import uuid4

from aera import encryption
from aera.storage import CompanyLocked, CompanyStore, _fsync_dir, _fsync_file, _new_file

MANIFEST_NAME = "manifest.json"
MANIFEST_FORMAT = 1
_CHUNK = 1024 * 1024


class BackupError(ValueError):
    pass


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _copy_under_read_lock(source, staged):
    """Byte-copy the company file while a SHARED lock blocks any writer's commit."""
    uri = source.resolve().as_uri() + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True, timeout=10, isolation_level=None)
    try:
        connection.execute("BEGIN")
        connection.execute("SELECT generation FROM company_state").fetchone()
        shutil.copyfile(source, staged)
        _fsync_file(staged)
        shutil.copymode(source, staged)
        source_digest = _sha256(source)
        connection.execute("COMMIT")
    except BaseException:
        connection.execute("ROLLBACK")
        raise
    finally:
        connection.close()
    return source_digest


def _write_manifest(folder, manifest):
    """Write the manifest through a synced temporary file and an atomic replace."""
    staged = folder / f".{MANIFEST_NAME}.{uuid4().hex}.partial"
    target = folder / MANIFEST_NAME
    try:
        with open(staged, "w", encoding="utf-8") as stream:
            stream.write(json.dumps(manifest, indent=2, sort_keys=True))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(staged, target)
    finally:
        if staged.exists():
            staged.unlink()


def backup_company(company_file, backup_root, *, now=None):
    """Copy company_file into a new timestamped folder under backup_root and verify the copy."""
    store = CompanyStore(company_file)
    if not store.path.is_file():
        raise FileNotFoundError(store.path)
    source = store.read()
    records_hash = store.records_hash()
    moment = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    stamp = moment.strftime("%Y%m%dT%H%M%S%fZ")
    root = Path(backup_root).absolute()
    root.mkdir(parents=True, exist_ok=True)
    folder = root / f"{store.path.stem}-{stamp}"
    folder.mkdir()  # refuses to reuse an existing backup folder
    target = folder / store.path.name
    staged = folder / f".{store.path.name}.{uuid4().hex}.partial"
    created = True
    try:
        source_digest = _copy_under_read_lock(store.path, staged)
        copy_digest = _sha256(staged)
        if copy_digest != source_digest:
            raise BackupError("backup copy hash does not match the company file")
        os.replace(staged, target)
        _fsync_dir(folder)
        manifest = {
            "format": MANIFEST_FORMAT,
            "created_at": moment.isoformat(),
            "file": target.name,
            "sha256": copy_digest,
            "size": target.stat().st_size,
            "company_id": source.metadata["company_id"],
            "generation": source.generation,
            "payload_hash": source.payload_hash,
            "records_hash": records_hash,
        }
        _write_manifest(folder, manifest)
        _fsync_dir(folder)
        _fsync_dir(root)
        # An encrypted company copy needs its key in this process to verify; keys are never written.
        key = store._key if store._key is not None else encryption.key_for(store.path)
        if key is not None:
            encryption.remember_key(target, key)
            try:
                verify_backup(folder)
            finally:
                encryption.forget_key(target)
        else:
            verify_backup(folder)
        return {"folder": str(folder), **manifest}
    except BaseException:
        # A failed backup leaves no half-made folder that looks like a backup candidate.
        if created:
            shutil.rmtree(folder, ignore_errors=True)
        raise
    finally:
        if staged.exists():
            staged.unlink()


def rotate_backups(root, keep):
    """Keep the newest `keep` backup folders under root and remove older ones. Only folders with a
    backup manifest are considered; other files and folders are left alone."""
    if type(keep) is not int or keep < 1:
        raise BackupError("keep must be a positive integer")
    folder = Path(root)
    if not folder.is_dir():
        raise BackupError("backup folder not found")
    backups = sorted((p for p in folder.iterdir()
                      if p.is_dir() and (p / MANIFEST_NAME).is_file() and not p.name.startswith(".")),
                     key=lambda p: p.name, reverse=True)
    removed = []
    for old in backups[keep:]:
        shutil.rmtree(old)
        removed.append(str(old))
    return removed


def verify_backup(folder, *, password=None):
    """Return the manifest if the backup folder is intact; raise BackupError otherwise.
    An encrypted company backup needs its company password (or an unlocked key in this process)."""
    folder = Path(folder)
    manifest_path = folder / MANIFEST_NAME
    if not manifest_path.is_file():
        raise BackupError("backup manifest is missing")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (ValueError, OSError) as error:
        raise BackupError("backup manifest is unreadable") from error
    if not isinstance(manifest, dict) or manifest.get("format") != MANIFEST_FORMAT:
        raise BackupError("unsupported backup manifest format")
    name = manifest.get("file")
    if not isinstance(name, str) or Path(name).name != name:
        raise BackupError("backup manifest names an invalid file")
    copy = folder / name
    if not copy.is_file():
        raise BackupError("backup company file is missing")
    if manifest.get("size") != copy.stat().st_size:
        raise BackupError("backup company file size does not match the manifest; backup is corrupt")
    if _sha256(copy) != manifest.get("sha256"):
        raise BackupError("backup company file hash does not match the manifest; backup is corrupt")
    try:
        store = CompanyStore(copy)
        try:
            snapshot = store.read()
        except CompanyLocked:
            if not password:
                raise BackupError("backup company file is encrypted; enter its company password") from None
            try:
                encryption.unlock_company(copy, password)
            except encryption.EncryptionError as error:
                raise BackupError(str(error)) from None
            snapshot = store.read()
        records_hash = store.records_hash()
    except BackupError:
        raise
    except Exception as error:
        raise BackupError("backup company file does not open as a valid .aera file") from error
    if (snapshot.metadata.get("company_id") != manifest.get("company_id")
            or snapshot.payload_hash != manifest.get("payload_hash")
            or records_hash != manifest.get("records_hash")
            or snapshot.generation != manifest.get("generation")):
        raise BackupError("backup contents do not match the manifest")
    return manifest


def restore_backup(folder, destination, *, confirm_overwrite=False, password=None):
    """Restore a verified backup into destination. Existing files are replaced only when
    confirm_overwrite is True. Both the staged copy and the final file are synced and checked; a
    failed check before replacement leaves any existing destination byte-for-byte unchanged."""
    manifest = verify_backup(folder, password=password)
    backup_copy = Path(folder) / manifest["file"]
    backup_key = encryption.key_for(backup_copy)
    target = CompanyStore(destination).path
    if not target.parent.is_dir():
        raise FileNotFoundError(target.parent)
    exists = target.exists()
    if exists and not confirm_overwrite:
        raise BackupError("destination already exists; restore writes a new file unless confirm_overwrite is set")
    staged = target.with_name(f".{target.stem}.{uuid4().hex}.restore.aera")
    try:
        shutil.copyfile(backup_copy, staged)
        _fsync_file(staged)
        shutil.copymode(backup_copy, staged)
        if _sha256(staged) != manifest["sha256"]:
            raise BackupError("restore copy hash does not match the manifest")
        if backup_key is not None:
            encryption.remember_key(staged, backup_key)
        try:
            staged_store = CompanyStore(staged)
            staged_snapshot = staged_store.read()
            staged_records_hash = staged_store.records_hash()
        except Exception as error:
            raise BackupError("restore copy does not open as a valid .aera file") from error
        finally:
            if backup_key is not None:
                encryption.forget_key(staged)
        if (staged_snapshot.metadata.get("company_id") != manifest.get("company_id")
                or staged_snapshot.payload_hash != manifest.get("payload_hash")
                or staged_records_hash != manifest.get("records_hash")
                or staged_snapshot.generation != manifest.get("generation")):
            raise BackupError("restore copy contents do not match the manifest")
        if exists:
            os.replace(staged, target)
            _fsync_dir(target.parent)
        else:
            _new_file(staged, target)
        encryption.forget_key(target)
        if backup_key is not None:
            encryption.remember_key(target, backup_key)
        try:
            restored = CompanyStore(target).read()
            restored_records_hash = CompanyStore(target).records_hash()
        finally:
            encryption.forget_key(target)
    finally:
        if staged.exists():
            staged.unlink()
    if (restored.payload_hash != manifest["payload_hash"]
            or restored_records_hash != manifest["records_hash"]
            or restored.generation != manifest["generation"]):
        raise BackupError("restored company does not match the backup")
    return {"path": str(target), "company_id": restored.metadata["company_id"],
            "generation": restored.generation, "payload_hash": restored.payload_hash}
