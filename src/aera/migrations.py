"""Company file format upgrade framework.

Format history as known to this project:
- Version 1 is a LEGACY layout defined here for migration testing. No version-1 file exists in
  the project history (the first committed envelope already wrote version 2). Version 1 is the
  version-2 layout without the retired_draft_ids table.
- Version 2 is the current format (storage.FORMAT_VERSION).

open_company() reads the version and then:
- refuses a file whose application id is wrong or whose version is unknown or newer than this
  app supports (the file is not touched);
- migrates an older file: the migration chain runs on a staged copy, the migrated copy is checked
  to hold the same logical records as the original, and only then does it replace the original
  atomically. A failure leaves the original bytes unchanged.

Future format N -> N+1 steps are added to MIGRATIONS as functions taking a sqlite3 connection
inside an open transaction. They must not change records; the logical fingerprint is compared.
"""
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
from uuid import uuid4

from aera.storage import (APPLICATION_ID, FORMAT_VERSION, CompanyStore, CompanyFormatError,
                          _fsync_dir, _fsync_file)


class UnsupportedFormatError(CompanyFormatError):
    pass


def _migrate_1_to_2(connection):
    """Version 1 lacks the retired draft identifier table; version 2 requires it."""
    connection.execute("CREATE TABLE retired_draft_ids (draft_id TEXT PRIMARY KEY, command_id TEXT NOT NULL)")


MIGRATIONS = {1: _migrate_1_to_2}
SUPPORTED_VERSIONS = tuple(range(1, FORMAT_VERSION + 1))


def _read_header(connection):
    application = connection.execute("PRAGMA application_id").fetchone()[0]
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    return application, version


def _fingerprint(connection):
    """Logical content of a company file, independent of the version-specific tables."""
    state = connection.execute("SELECT metadata, generation, payload_hash, closed_through, "
                               "native_payload FROM company_state WHERE singleton=1").fetchone()
    records = None
    if connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='records'").fetchone():
        row = connection.execute("SELECT body, body_hash FROM records WHERE singleton=1").fetchone()
        records = None if row is None else [row[0], row[1]]
    retired = []
    if connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='retired_draft_ids'").fetchone():
        retired = connection.execute("SELECT draft_id, command_id FROM retired_draft_ids ORDER BY draft_id").fetchall()
    return json.dumps({
        "state": [state[0], state[1], state[2], state[3], bytes(state[4]).hex()],
        "records": records,
        "drafts": connection.execute("SELECT draft_id, revision, payload FROM drafts ORDER BY draft_id").fetchall(),
        "retired_drafts": retired,
        "audit": connection.execute("SELECT sequence, action, actor, occurred_at, generation, before_hash, "
                                    "after_hash, details FROM audit_events ORDER BY sequence").fetchall(),
        "receipts": connection.execute("SELECT command_id, request_hash, result FROM receipts "
                                       "ORDER BY command_id").fetchall(),
    }, sort_keys=True, default=str)


def _file_digest(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _run_chain(connection, version):
    while version < FORMAT_VERSION:
        step = MIGRATIONS.get(version)
        if step is None:
            raise UnsupportedFormatError(f"no migration from format {version}")
        connection.execute("BEGIN IMMEDIATE")
        try:
            step(connection)
            version += 1
            connection.execute(f"PRAGMA user_version={version}")
            connection.execute("COMMIT")
        except BaseException:
            connection.execute("ROLLBACK")
            raise
    return version


def open_company(path):
    """Return a CompanyStore for path, migrating an older supported file first."""
    store = CompanyStore(path)
    if not store.path.is_file():
        raise FileNotFoundError(store.path)
    source_mode = stat.S_IMODE(store.path.stat().st_mode)
    source_digest = _file_digest(store.path)
    source = sqlite3.connect(store.path.resolve().as_uri() + "?mode=ro", uri=True, isolation_level=None)
    try:
        application, version = _read_header(source)
        if application != APPLICATION_ID:
            raise CompanyFormatError("Not an Aera company file.")
        if version > FORMAT_VERSION:
            raise UnsupportedFormatError(
                f"company file is format {version}; this app supports up to {FORMAT_VERSION}. Refused, file unchanged.")
        if version not in SUPPORTED_VERSIONS:
            raise UnsupportedFormatError(f"company file format {version} is not supported")
        if version == FORMAT_VERSION:
            return store
        before = _fingerprint(source)
        staged = store.path.with_name(f".{store.path.name}.{uuid4().hex}.migrate")
        target = sqlite3.connect(staged, isolation_level=None)
        try:
            source.backup(target)
        finally:
            target.close()
    finally:
        source.close()
    try:
        migrated = sqlite3.connect(staged, isolation_level=None)
        try:
            _run_chain(migrated, version)
            if _read_header(migrated) != (APPLICATION_ID, FORMAT_VERSION):
                raise CompanyFormatError("migration did not produce the current format")
            if _fingerprint(migrated) != before:
                raise CompanyFormatError("migration changed logical records; original file kept")
        finally:
            migrated.close()
        _fsync_file(staged)
        # The staged copy must keep the company file's original permissions. A migration may not
        # make a private file readable to other users, or leave it world-writable.
        os.chmod(staged, source_mode)
        if _file_digest(store.path) != source_digest:
            raise CompanyFormatError("company file changed during migration; the original file was kept")
        os.replace(staged, store.path)
        _fsync_dir(store.path.parent)
    finally:
        if staged.exists():
            staged.unlink()
    return store
