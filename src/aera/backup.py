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

from aera.storage import CompanyStore, _new_file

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
        source_digest = _sha256(source)
        connection.execute("COMMIT")
    except BaseException:
        connection.execute("ROLLBACK")
        raise
    finally:
        connection.close()
    return source_digest


def backup_company(company_file, backup_root, *, now=None, keep=None):
    """Copy company_file into a new timestamped folder under backup_root and verify the copy.
    When keep is given, old verified backups under backup_root are pruned to at most keep folders."""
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
    try:
        source_digest = _copy_under_read_lock(store.path, staged)
        copy_digest = _sha256(staged)
        if copy_digest != source_digest:
            raise BackupError("backup copy hash does not match the company file")
        os.replace(staged, target)
    finally:
        if staged.exists():
            staged.unlink()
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
    (folder / MANIFEST_NAME).write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    verify_backup(folder)
    result = {"folder": str(folder), **manifest}
    if keep is not None:
        result["pruned"] = prune_backups(backup_root, keep)["removed"]
    return result


def prune_backups(backup_root, keep):
    """Delete the oldest verified backups under backup_root until at most keep remain.

    Only folders whose manifest and copy verify are deleted. A folder that fails verification (or has
    no manifest) is left in place and listed under skipped, never deleted. Returns the removed, kept
    and skipped folder paths."""
    if type(keep) is not int or isinstance(keep, bool) or keep < 1:
        raise BackupError("keep must be a whole number of at least 1")
    root = Path(backup_root).absolute()
    if not root.is_dir():
        return {"removed": [], "kept": [], "skipped": []}
    verified, skipped = [], []
    for folder in sorted(p for p in root.iterdir() if p.is_dir()):
        if not (folder / MANIFEST_NAME).is_file():
            continue  # not a backup folder; leave unrelated folders alone
        try:
            manifest = verify_backup(folder)
        except (BackupError, OSError, ValueError) as error:
            skipped.append({"folder": str(folder), "reason": str(error)})
            continue
        verified.append((manifest["created_at"], folder.name, folder))
    verified.sort()  # oldest first by creation time, then folder name
    excess = verified[:-keep] if len(verified) > keep else []
    removed = []
    for _created, _name, folder in excess:
        shutil.rmtree(folder)
        removed.append(str(folder))
    kept = [str(folder) for _created, _name, folder in verified[len(excess):]]
    return {"removed": removed, "kept": kept, "skipped": skipped}


def verify_backup(folder):
    """Return the manifest if the backup folder is intact; raise BackupError otherwise."""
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
    if _sha256(copy) != manifest.get("sha256"):
        raise BackupError("backup company file hash does not match the manifest; backup is corrupt")
    try:
        store = CompanyStore(copy)
        snapshot = store.read()
        records_hash = store.records_hash()
    except Exception as error:
        raise BackupError("backup company file does not open as a valid .aera file") from error
    if (snapshot.metadata.get("company_id") != manifest.get("company_id")
            or snapshot.payload_hash != manifest.get("payload_hash")
            or records_hash != manifest.get("records_hash")
            or snapshot.generation != manifest.get("generation")):
        raise BackupError("backup contents do not match the manifest")
    return manifest


def restore_backup(folder, destination, *, confirm_overwrite=False):
    """Restore a verified backup into destination. Existing files are replaced only when
    confirm_overwrite is True."""
    manifest = verify_backup(folder)
    target = CompanyStore(destination).path
    if not target.parent.is_dir():
        raise FileNotFoundError(target.parent)
    exists = target.exists()
    if exists and not confirm_overwrite:
        raise BackupError("destination already exists; restore writes a new file unless confirm_overwrite is set")
    staged = target.with_name(f".{target.name}.{uuid4().hex}.restore")
    try:
        shutil.copyfile(Path(folder) / manifest["file"], staged)
        if _sha256(staged) != manifest["sha256"]:
            raise BackupError("restore copy hash does not match the manifest")
        if exists:
            os.replace(staged, target)
        else:
            _new_file(staged, target)
    finally:
        if staged.exists():
            staged.unlink()
    restored = CompanyStore(target).read()
    if restored.payload_hash != manifest["payload_hash"]:
        raise BackupError("restored company does not match the backup")
    return {"path": str(target), "company_id": restored.metadata["company_id"],
            "generation": restored.generation, "payload_hash": restored.payload_hash}
