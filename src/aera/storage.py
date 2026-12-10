"""Transactional company envelope. Native bytes are opaque; no shadow ledger."""
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from datetime import date, datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
from uuid import UUID, uuid4

from .backup_security import (backup_context, decrypt_backup, encrypt_backup,
                              rotate_backup_key, encrypt_company_file, decrypt_company_file)
from .backup_security import _write_private

APPLICATION_ID = 0x41455241
FORMAT_VERSION = 2
MAX_PAYLOAD = 256 * 1024 * 1024

class CompanyFormatError(ValueError):
    pass

class RevisionConflict(ValueError):
    pass

class IdempotencyConflict(ValueError):
    pass

class PeriodLocked(ValueError):
    pass

class CompanyEncryptionError(ValueError):
    pass

@dataclass(frozen=True)
class CompanySnapshot:
    metadata: dict
    generation: int
    native_payload: bytes
    payload_hash: str
    closed_through: date | None

@dataclass(frozen=True)
class Receipt:
    command_id: str
    generation: int
    payload_hash: str
    native_transaction_id: str

def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False,
                      ensure_ascii=True)

def _identity(value):
    if not isinstance(value, str):
        raise ValueError("Identity must be a UUID string.")
    result = UUID(value)
    if not result.int:
        raise ValueError("Identity cannot be zero.")
    return str(result)

def _payload(value):
    if not isinstance(value, bytes) or not 0 < len(value) <= MAX_PAYLOAD:
        raise ValueError("A nonempty native payload within the format size limit is required.")
    return hashlib.sha256(value).hexdigest()

def _revision(value):
    if type(value) is not int or value < 0:
        raise ValueError("Expected revision must be a nonnegative integer.")

def _actor(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 200:
        raise ValueError("An explicit actor is required.")
    return value.strip()

def _request_hash(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError("A canonical SHA-256 command hash is required.")
    return value

def _backup_password(value):
    if not isinstance(value, str) or len(value) < 8 or not value.strip():
        raise ValueError("Company backup passwords must contain at least 8 non-whitespace characters.")

def _company_password(value):
    if not isinstance(value, str) or len(value) < 8 or not value.strip():
        raise CompanyEncryptionError("Company encryption passwords must contain at least 8 non-whitespace characters.")

def _now():
    return datetime.now(timezone.utc).isoformat()

def _new_file(staged, destination):
    # Windows rename refuses existing destinations. POSIX link provides the same
    # no-replace guarantee; both operations stay on the destination filesystem.
    if os.name == "nt":
        os.rename(staged, destination)
    else:
        os.link(staged, destination)
        staged.unlink()

class CompanyStore:
    def __init__(self, path, encryption_password=None):
        self.path = Path(path).absolute()
        if self.path.suffix.lower() != ".aera":
            raise ValueError("Company files must use the .aera extension.")
        if encryption_password is not None:
            _company_password(encryption_password)
        self.encryption_password = encryption_password

    @classmethod
    def create(cls, path, metadata, native_payload, *, encryption_password=None):
        store = cls(path, encryption_password)
        if store.path.exists():
            raise FileExistsError(store.path)
        if not store.path.parent.is_dir():
            raise FileNotFoundError(store.path.parent)
        if not isinstance(metadata, dict):
            raise ValueError("Company metadata must be an object.")
        _identity(metadata.get("company_id"))
        encoded = _json(metadata)
        digest = _payload(native_payload)
        staged = store.path.with_name("." + store.path.name + "." + uuid4().hex + ".create")
        connection = None
        try:
            fd = os.open(staged, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(fd)
            connection = sqlite3.connect(staged, isolation_level=None)
            connection.execute("PRAGMA journal_mode=DELETE")
            connection.execute("PRAGMA synchronous=FULL")
            connection.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE company_state (
                    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                    metadata TEXT NOT NULL, generation INTEGER NOT NULL,
                    native_payload BLOB NOT NULL, payload_hash TEXT NOT NULL,
                    closed_through TEXT);
                CREATE TABLE drafts (
                    draft_id TEXT PRIMARY KEY, revision INTEGER NOT NULL,
                    payload TEXT NOT NULL, updated_at TEXT NOT NULL);
                CREATE TABLE retired_draft_ids (
                    draft_id TEXT PRIMARY KEY, command_id TEXT NOT NULL);
                CREATE TABLE audit_events (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT NOT NULL,
                    actor TEXT NOT NULL, occurred_at TEXT NOT NULL,
                    generation INTEGER NOT NULL, before_hash TEXT, after_hash TEXT NOT NULL,
                    details TEXT NOT NULL);
                CREATE TABLE receipts (
                    command_id TEXT PRIMARY KEY, request_hash TEXT NOT NULL,
                    result TEXT NOT NULL);
            """)
            # Header and schema initialization share one durable transaction.
            connection.execute(f"PRAGMA application_id={APPLICATION_ID}")
            connection.execute(f"PRAGMA user_version={FORMAT_VERSION}")
            connection.execute("INSERT INTO company_state VALUES(1,?,0,?,?,NULL)",
                               (encoded, native_payload, digest))
            connection.execute("INSERT INTO audit_events(action,actor,occurred_at,generation,"
                               "before_hash,after_hash,details) VALUES(?,?,?,?,?,?,?)",
                               ("company.created", "company-setup", _now(), 0, None, digest,
                                _json({"company_id": metadata["company_id"]})))
            connection.commit()
            connection.close()
            connection = None
            if encryption_password is None:
                _new_file(staged, store.path)
            else:
                encrypted = encrypt_company_file(staged.read_bytes(), encryption_password)
                encrypted_staged = staged.with_name(staged.name + ".encrypted")
                _write_private(encrypted_staged, encrypted)
                _new_file(encrypted_staged, store.path)
        finally:
            if connection is not None:
                connection.close()
            if staged.exists():
                staged.unlink()
        return store

    @contextmanager
    def _connection(self, *, write=False):
        if not self.path.is_file():
            raise FileNotFoundError(self.path)
        temporary = None
        source = self.path
        raw = self.path.read_bytes()
        if raw.startswith(b"AERA-COMPANY-1\0"):
            if self.encryption_password is None:
                raise CompanyEncryptionError("An encryption password is required to open this company file.")
            try:
                plaintext = decrypt_company_file(raw, self.encryption_password)
            except Exception as error:
                raise CompanyEncryptionError("Company file authentication failed.") from error
            temporary = self.path.with_name("." + self.path.name + "." + uuid4().hex + ".open")
            _write_private(temporary, plaintext)
            source = temporary
        elif self.encryption_password is not None:
            raise CompanyEncryptionError("The supplied encryption password requires an encrypted company file.")
        uri = source.resolve().as_uri() + "?mode=rw"
        connection = None
        try:
            connection = sqlite3.connect(uri, uri=True, timeout=10, isolation_level=None)
            connection.row_factory = sqlite3.Row
            if (connection.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID
                    or connection.execute("PRAGMA user_version").fetchone()[0] != FORMAT_VERSION):
                raise CompanyFormatError("Unknown or unsupported Aera company format.")
            connection.execute("PRAGMA synchronous=FULL")
            connection.execute("PRAGMA foreign_keys=ON")
        except sqlite3.DatabaseError as error:
            if connection is not None:
                connection.close()
            if temporary is not None and temporary.exists():
                temporary.unlink()
            raise CompanyFormatError("Invalid or unreadable Aera company file.") from error
        except BaseException:
            if connection is not None:
                connection.close()
            if temporary is not None and temporary.exists():
                temporary.unlink()
            raise
        try:
            yield connection
        except BaseException:
            raise
        else:
            if temporary is not None and write:
                try:
                    encrypted = encrypt_company_file(connection.serialize(), self.encryption_password)
                    replacement = self.path.with_name("." + self.path.name + "." + uuid4().hex + ".replace")
                    _write_private(replacement, encrypted)
                    os.replace(replacement, self.path)
                except sqlite3.DatabaseError as error:
                    raise CompanyFormatError("Encrypted company data could not be saved.") from error
        finally:
            if connection is not None:
                connection.close()
            if temporary is not None and temporary.exists():
                temporary.unlink()

    @staticmethod
    def _snapshot(connection):
        row = connection.execute("SELECT * FROM company_state WHERE singleton=1").fetchone()
        if row is None:
            raise CompanyFormatError("Company manifest is missing.")
        payload = bytes(row["native_payload"])
        if _payload(payload) != row["payload_hash"]:
            raise CompanyFormatError("Native payload checksum mismatch.")
        try:
            metadata = json.loads(row["metadata"])
            _identity(metadata["company_id"])
            _revision(row["generation"])
            closed = date.fromisoformat(row["closed_through"]) if row["closed_through"] else None
        except (ValueError, TypeError, KeyError) as error:
            raise CompanyFormatError("Invalid company manifest.") from error
        return CompanySnapshot(deepcopy(metadata), row["generation"], payload,
                               row["payload_hash"], closed)

    def read(self, *, permissions=None, company_id=None):
        with self._connection() as connection:
            snapshot = self._snapshot(connection)
            if permissions is not None:
                scoped_company = _identity(company_id) if company_id is not None else None
                if scoped_company is not None and scoped_company != snapshot.metadata["company_id"]:
                    raise CompanyFormatError("Company scope does not match the company file.")
                permissions.authorize("view", company_id=scoped_company or snapshot.metadata["company_id"])
            return snapshot

    def rotate_encryption_key(self, new_password):
        """Re-encrypt an encrypted company file without changing its SQLite bytes."""
        if self.encryption_password is None:
            raise CompanyEncryptionError("The current encryption password is required.")
        _company_password(new_password)
        if not self.path.is_file() or not self.path.read_bytes().startswith(b"AERA-COMPANY-1\0"):
            raise CompanyEncryptionError("Only encrypted company files can rotate an encryption key.")
        try:
            plaintext = decrypt_company_file(self.path.read_bytes(), self.encryption_password)
        except Exception as error:
            raise CompanyEncryptionError("Company file authentication failed.") from error
        replacement = self.path.with_name("." + self.path.name + "." + uuid4().hex + ".rotate")
        try:
            _write_private(replacement, encrypt_company_file(plaintext, new_password))
            os.replace(replacement, self.path)
        finally:
            if replacement.exists():
                replacement.unlink()
        self.encryption_password = new_password
        return self

    def create_backup(self, password, context=None, *, permissions=None, company_id=None,
                      record_audit=True):
        """Return an authenticated encrypted copy of the complete envelope."""
        _backup_password(password)
        snapshot = self.read()
        if context is None:
            context = snapshot.metadata["company_id"].encode("ascii")
        if not isinstance(context, bytes):
            raise ValueError("Backup context must be bytes.")
        scoped_company = _identity(company_id) if company_id is not None else None
        if scoped_company is not None and scoped_company != snapshot.metadata.get("company_id"):
            raise CompanyFormatError("Backup company does not match the requested company.")
        if scoped_company is not None and context != scoped_company.encode("ascii"):
            raise CompanyFormatError("Backup context does not match the requested company.")
        if permissions is not None:
            permissions.authorize("create_backup", company_id=scoped_company or snapshot.metadata["company_id"])
        if record_audit is not True:
            if record_audit is not False:
                raise ValueError("Backup audit option must be boolean.")
            return encrypt_backup(self.path.read_bytes(), password, context)
        with self._write() as connection:
            current = self._snapshot(connection)
            connection.execute(
                "INSERT INTO audit_events(action,actor,occurred_at,generation,before_hash,after_hash,details) "
                "VALUES(?,?,?,?,?,?,?)",
                ("backup.created", "backup-system", _now(), current.generation,
                 current.payload_hash, current.payload_hash,
                 _json({"context_sha256": hashlib.sha256(context).hexdigest()})))
            # Serialize the transaction's candidate bytes before commit.  If
            # encryption fails, _write rolls back the audit event as well.
            return encrypt_backup(connection.serialize(), password, context)

    @staticmethod
    def rotate_backup(envelope, old_password, new_password, context=None, *,
                      permissions=None, company_id=None):
        """Rotate an encrypted backup key without exposing plaintext bytes."""
        _backup_password(old_password)
        _backup_password(new_password)
        if context is None:
            context = backup_context(envelope)
        if company_id is not None:
            try:
                expected_context = _identity(company_id).encode("ascii")
            except (TypeError, ValueError):
                expected_context = str(company_id).encode("utf-8")
            if context != expected_context:
                raise CompanyFormatError("Backup company does not match the requested company.")
        if permissions is not None:
            permissions.authorize("restore_backup", company_id=company_id)
        return rotate_backup_key(envelope, old_password, new_password, context)

    @classmethod
    def restore_backup(cls, path, envelope, password, context=None, *, permissions=None,
                       company_id=None, encryption_password=None):
        """Restore a verified backup without overwriting an existing company."""
        scoped_company = _identity(company_id) if company_id is not None else None
        if context is None:
            context = scoped_company.encode("ascii") if scoped_company is not None else backup_context(envelope)
        if permissions is not None:
            permissions.authorize("restore_backup", company_id=scoped_company)
        if encryption_password is not None:
            _company_password(encryption_password)
        store = cls(path)
        if store.path.exists():
            raise FileExistsError(store.path)
        if not store.path.parent.is_dir():
            raise FileNotFoundError(store.path.parent)
        raw = decrypt_backup(envelope, password, context)
        staged = store.path.with_name("." + uuid4().hex + ".restore.aera")
        try:
            _write_private(staged, raw)
            candidate = cls(staged)
            restored = candidate.read()
            if (encryption_password is None and
                    restored.metadata.get("security") == "encrypted-development"):
                raise CompanyEncryptionError(
                    "This backup requires an encryption password for restore.")
            if scoped_company is not None and restored.metadata.get("company_id") != scoped_company:
                raise CompanyFormatError("Backup company does not match the requested company.")
            with candidate._write() as connection:
                current = candidate._snapshot(connection)
                connection.execute(
                    "INSERT INTO audit_events(action,actor,occurred_at,generation,before_hash,after_hash,details) "
                    "VALUES(?,?,?,?,?,?,?)",
                    ("backup.restored", "backup-system", _now(), current.generation,
                     current.payload_hash, current.payload_hash,
                     _json({"source_envelope_sha256": hashlib.sha256(envelope).hexdigest()})))
            if encryption_password is None:
                _new_file(staged, store.path)
            else:
                encrypted = encrypt_company_file(staged.read_bytes(), encryption_password)
                encrypted_staged = staged.with_name(staged.name + ".encrypted")
                _write_private(encrypted_staged, encrypted)
                _new_file(encrypted_staged, store.path)
        finally:
            if staged.exists():
                staged.unlink()
        return cls(store.path, encryption_password)

    def rename(self, name, *, actor, expected_generation, permissions=None, company_id=None):
        _revision(expected_generation)
        actor = _actor(actor)
        if not isinstance(name, str) or not name.strip() or len(name) > 200:
            raise ValueError("Company name must contain 1 to 200 characters.")
        with self._write() as connection:
            before = self._snapshot(connection)
            scoped_company = _identity(company_id) if company_id is not None else None
            if scoped_company is not None and scoped_company != before.metadata["company_id"]:
                raise CompanyFormatError("Company scope does not match the company file.")
            if permissions is not None:
                permissions.authorize("manage_company", company_id=scoped_company or before.metadata["company_id"])
            if before.generation != expected_generation:
                raise RevisionConflict("Company changed; reload and retry.")
            metadata = dict(before.metadata)
            old_name = metadata.get("name")
            metadata["name"] = name.strip()
            generation = before.generation + 1
            encoded = _json(metadata)
            connection.execute("UPDATE company_state SET metadata=?,generation=? WHERE singleton=1",
                               (encoded, generation))
            connection.execute("INSERT INTO audit_events(action,actor,occurred_at,generation,before_hash,after_hash,details) VALUES(?,?,?,?,?,?,?)",
                               ("company.renamed", actor, _now(), generation, before.payload_hash,
                                before.payload_hash, _json({"from": old_name, "to": metadata["name"]})))
            return generation

    @contextmanager
    def _write(self):
        connection_context = (self._connection(write=True) if self.encryption_password is not None
                              else self._connection())
        with connection_context as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                yield connection
                connection.commit()
            except BaseException:
                connection.rollback()
                raise

    def get_receipt(self, command_id, request_hash, *, permissions=None, company_id=None):
        self._authorize_company(permissions, company_id, "view")
        command_id = _identity(command_id)
        request_hash = _request_hash(request_hash)
        with self._connection() as connection:
            return self._receipt(connection, command_id, request_hash)

    @staticmethod
    def _receipt(connection, command_id, request_hash):
        row = connection.execute("SELECT request_hash,result FROM receipts WHERE command_id=?",
                                 (command_id,)).fetchone()
        if row is None:
            return None
        if row["request_hash"] != request_hash:
            raise IdempotencyConflict("This command ID was already used for different content.")
        return Receipt(**json.loads(row["result"]))

    def _authorize_company(self, permissions, company_id, action):
        if permissions is None:
            return
        snapshot = self.read()
        scoped_company = _identity(company_id) if company_id is not None else None
        if scoped_company is not None and scoped_company != snapshot.metadata["company_id"]:
            raise CompanyFormatError("Company scope does not match the company file.")
        permissions.authorize(action, company_id=scoped_company or snapshot.metadata["company_id"])

    def _authorize_drafts(self, permissions, company_id):
        self._authorize_company(permissions, company_id, "manage_drafts")

    def publish(self, *, expected_generation, command_id, request_hash, native_payload,
                native_transaction_id, actor, posted_on, draft_id=None, draft_revision=None,
                permissions=None, company_id=None):
        _revision(expected_generation)
        command_id = _identity(command_id)
        native_transaction_id = _identity(native_transaction_id)
        _actor(actor)
        request_hash = _request_hash(request_hash)
        if type(posted_on) is not date:
            raise ValueError("A calendar posting date is required.")
        if (draft_id is None) != (draft_revision is None):
            raise ValueError("Draft ID and draft revision must be supplied together.")
        if draft_id is not None:
            if not isinstance(draft_id, str) or not draft_id.strip() or len(draft_id) > 128:
                raise ValueError("Draft ID must contain 1 to 128 characters when supplied.")
            draft_id = draft_id.strip()
            _revision(draft_revision)
        digest = _payload(native_payload)
        with self._write() as connection:
            before = self._snapshot(connection)
            scoped_company = _identity(company_id) if company_id is not None else None
            if scoped_company is not None and scoped_company != before.metadata["company_id"]:
                raise CompanyFormatError("Company scope does not match the company file.")
            if permissions is not None:
                permissions.authorize("post_journal", company_id=scoped_company or before.metadata["company_id"])
            existing = self._receipt(connection, command_id, request_hash)
            if existing is not None:
                return existing
            if before.generation != expected_generation:
                raise RevisionConflict("Company changed; reload and validate again.")
            if before.closed_through is not None and posted_on <= before.closed_through:
                raise PeriodLocked("Posting date is in a closed accounting period.")
            if draft_id is not None:
                row = connection.execute("SELECT revision FROM drafts WHERE draft_id=?", (draft_id,)).fetchone()
                if row is None or row[0] != draft_revision:
                    raise RevisionConflict("Draft changed; reload before posting.")
            generation = before.generation + 1
            result = Receipt(command_id, generation, digest, native_transaction_id)
            connection.execute("UPDATE company_state SET generation=?,native_payload=?,payload_hash=? "
                               "WHERE singleton=1", (generation, native_payload, digest))
            connection.execute("INSERT INTO audit_events(action,actor,occurred_at,generation,"
                               "before_hash,after_hash,details) VALUES(?,?,?,?,?,?,?)",
                               ("journal.posted", actor, _now(), generation, before.payload_hash, digest,
                                _json({"command_id": command_id, "transaction_id": native_transaction_id,
                                       "posted_on": posted_on.isoformat(), "request_hash": request_hash})))
            connection.execute("INSERT INTO receipts VALUES(?,?,?)",
                               (command_id, request_hash, _json(result.__dict__)))
            if draft_id is not None:
                # Consumed IDs never start a second revision lifetime: stale
                # editors must not overwrite a newly reused ID (the ABA case).
                connection.execute("INSERT INTO retired_draft_ids VALUES(?,?)",
                                   (draft_id, command_id))
                connection.execute("DELETE FROM drafts WHERE draft_id=?", (draft_id,))
            return result

    def save_draft(self, draft_id, payload, expected_revision, *, permissions=None, company_id=None):
        self._authorize_drafts(permissions, company_id)
        _revision(expected_revision)
        if not isinstance(draft_id, str) or not draft_id.strip() or len(draft_id) > 128:
            raise ValueError("A nonempty draft ID of at most 128 characters is required.")
        draft_id = draft_id.strip()
        if not isinstance(payload, dict):
            raise ValueError("Draft content must be a JSON object.")
        encoded = _json(payload)
        if len(encoded.encode("utf-8")) > 1_048_576:
            raise ValueError("Draft exceeds the one-megabyte form limit.")
        with self._write() as connection:
            if connection.execute("SELECT 1 FROM retired_draft_ids WHERE draft_id=?",
                                  (draft_id,)).fetchone() is not None:
                raise RevisionConflict("This draft was already posted; start a new draft ID.")
            row = connection.execute("SELECT revision FROM drafts WHERE draft_id=?", (draft_id,)).fetchone()
            current = row[0] if row else 0
            if current != expected_revision:
                raise RevisionConflict("Draft changed; preserve both edits and reload.")
            revision = current + 1
            connection.execute("INSERT INTO drafts VALUES(?,?,?,?) ON CONFLICT(draft_id) "
                               "DO UPDATE SET revision=excluded.revision,payload=excluded.payload,"
                               "updated_at=excluded.updated_at", (draft_id, revision, encoded, _now()))
            return revision

    def list_drafts(self, *, limit: int = 100, offset: int = 0,
                    permissions=None, company_id=None) -> list[dict]:
        self._authorize_drafts(permissions, company_id)
        """List saved draft metadata, newest first, without loading payloads."""
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError("Draft limit must be an integer from 1 to 1000.")
        if type(offset) is not int or not 0 <= offset <= 9223372036854775807:
            raise ValueError("Draft offset must be a nonnegative signed 64-bit integer.")
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT draft_id,revision,updated_at FROM drafts "
                "ORDER BY updated_at DESC,draft_id ASC LIMIT ? OFFSET ?", (limit, offset))
            return [dict(row) for row in rows]

    def get_draft(self, draft_id, *, permissions=None, company_id=None):
        self._authorize_drafts(permissions, company_id)
        if not isinstance(draft_id, str) or not draft_id.strip():
            raise ValueError("A nonempty draft ID is required.")
        draft_id = draft_id.strip()
        with self._connection() as connection:
            row = connection.execute("SELECT * FROM drafts WHERE draft_id=?", (draft_id,)).fetchone()
            return None if row is None else {"draft_id": row["draft_id"], "revision": row["revision"],
                                             "payload": json.loads(row["payload"]), "updated_at": row["updated_at"]}

    def close_period(self, closed_through, *, actor, expected_generation,
                     permissions=None, company_id=None):
        actor = _actor(actor)
        _revision(expected_generation)
        if type(closed_through) is not date:
            raise ValueError("A calendar lock date is required.")
        with self._write() as connection:
            before = self._snapshot(connection)
            scoped_company = _identity(company_id) if company_id is not None else None
            if scoped_company is not None and scoped_company != before.metadata["company_id"]:
                raise CompanyFormatError("Company scope does not match the company file.")
            if permissions is not None:
                permissions.authorize("close_period", company_id=scoped_company or before.metadata["company_id"])
            if before.generation != expected_generation:
                raise RevisionConflict("Company changed; reload before closing.")
            if before.closed_through is not None and closed_through < before.closed_through:
                raise PeriodLocked("Reopening requires a separate approved workflow.")
            if before.closed_through == closed_through:
                return before.generation
            generation = before.generation + 1
            connection.execute("UPDATE company_state SET generation=?,closed_through=? WHERE singleton=1",
                               (generation, closed_through.isoformat()))
            connection.execute("INSERT INTO audit_events(action,actor,occurred_at,generation,"
                               "before_hash,after_hash,details) VALUES(?,?,?,?,?,?,?)",
                               ("period.closed", actor, _now(), generation, before.payload_hash, before.payload_hash,
                                _json({"closed_through": closed_through.isoformat()})))
            return generation

    def audit_events(self, *, permissions=None, company_id=None):
        self._authorize_company(permissions, company_id, "view")
        with self._connection() as connection:
            return [dict(row) for row in connection.execute("SELECT * FROM audit_events ORDER BY sequence")]
