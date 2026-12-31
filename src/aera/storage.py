"""Transactional company envelope. Native bytes are opaque; no shadow ledger."""
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
from uuid import UUID, uuid4

from . import audit_log, encryption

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

class CompanyLocked(ValueError):
    """The company file is encrypted and this process has not unlocked it."""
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

# Event names for edits and deletes of posted transactions (the legacy event rows; reconciliation reads them).
_TRANSACTION_EVENT = {"edit": "transaction.edited", "delete": "transaction.deleted"}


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
    def __init__(self, path, key=None):
        self.path = Path(path).absolute()
        if self.path.suffix.lower() != ".aera":
            raise ValueError("Company files must use the .aera extension.")
        self._key = key

    def _key_for(self, metadata):
        """The 32-byte company key when the file is encrypted, otherwise None."""
        header = metadata.get("encryption") if isinstance(metadata, dict) else None
        if not isinstance(header, dict):
            return None
        key = self._key if self._key is not None else encryption.key_for(self.path)
        if key is None:
            raise CompanyLocked("This company file is encrypted. Unlock it with its company password first.")
        return key

    def _connection_key(self, connection):
        row = connection.execute("SELECT metadata FROM company_state WHERE singleton=1").fetchone()
        if row is None:
            raise CompanyFormatError("Company manifest is missing.")
        return self._key_for(json.loads(row["metadata"]))

    def _stored_payload(self, metadata, native_payload):
        """Bytes written to the native_payload column (encrypted when the file is encrypted)."""
        key = self._key_for(metadata)
        return native_payload if key is None else encryption.encrypt(native_payload, key)

    def _stored_records(self, text, metadata):
        key = self._key_for(metadata)
        return text if key is None else encryption.encrypt_text(text, key)

    @classmethod
    def create(cls, path, metadata, native_payload, *, password=None):
        if not isinstance(metadata, dict):
            raise ValueError("Company metadata must be an object.")
        _identity(metadata.get("company_id"))
        key = None
        stored_payload = native_payload
        if password is not None:
            key, header = encryption.new_key(password)
            metadata = dict(metadata)
            metadata["encryption"] = header
            metadata["security"] = "encrypted-chacha20-poly1305"
            stored_payload = encryption.encrypt(native_payload, key)
        store = cls(path, key=key)
        if store.path.exists():
            raise FileExistsError(store.path)
        if not store.path.parent.is_dir():
            raise FileNotFoundError(store.path.parent)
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
                               (encoded, stored_payload, digest))
            connection.execute("INSERT INTO audit_events(action,actor,occurred_at,generation,"
                               "before_hash,after_hash,details) VALUES(?,?,?,?,?,?,?)",
                               ("company.created", "company-setup", _now(), 0, None, digest,
                                _json({"company_id": metadata["company_id"]})))
            connection.commit()
            connection.close()
            connection = None
            _new_file(staged, store.path)
        finally:
            if connection is not None:
                connection.close()
            if staged.exists():
                staged.unlink()
        if key is not None:
            encryption.remember_key(store.path, key)
        return store

    def save_records(self, text):
        """Store the versioned records document in its own table; the envelope format is unchanged."""
        if not isinstance(text, str) or not text:
            raise ValueError("records must be a non-empty string")
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = self._records_row(connection)
                self._write_records(connection, text, None if row is None else row["body"])
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise

    def _records_row(self, connection):
        """Plaintext records row (decrypted when the company file is encrypted)."""
        exists = connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='records'").fetchone()
        if exists is None:
            return None
        row = connection.execute("SELECT body, body_hash FROM records WHERE singleton=1").fetchone()
        if row is None:
            return None
        key = self._connection_key(connection)
        body = row["body"]
        if key is not None:
            try:
                body = encryption.decrypt_text(body, key)
            except encryption.EncryptionError as error:
                raise CompanyFormatError(f"Records cannot be decrypted: {error}") from None
        return {"body": body, "body_hash": row["body_hash"]}

    def load_records(self):
        with self._connection() as connection:
            row = self._records_row(connection)
        if row is None:
            return None
        if hashlib.sha256(row["body"].encode("utf-8")).hexdigest() != row["body_hash"]:
            raise CompanyFormatError("Records checksum mismatch.")
        return row["body"]

    def records_hash(self):
        with self._connection() as connection:
            row = self._records_row(connection)
        return None if row is None else row["body_hash"]

    @contextmanager
    def _connection(self):
        if not self.path.is_file():
            raise FileNotFoundError(self.path)
        uri = self.path.resolve().as_uri() + "?mode=rw"
        connection = sqlite3.connect(uri, uri=True, timeout=10, isolation_level=None)
        try:
            connection.row_factory = sqlite3.Row
            if (connection.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID
                    or connection.execute("PRAGMA user_version").fetchone()[0] != FORMAT_VERSION):
                raise CompanyFormatError("Unknown or unsupported Aera company format.")
            connection.execute("PRAGMA synchronous=FULL")
            connection.execute("PRAGMA foreign_keys=ON")
            yield connection
        finally:
            connection.close()

    def _snapshot(self, connection):
        row = connection.execute("SELECT * FROM company_state WHERE singleton=1").fetchone()
        if row is None:
            raise CompanyFormatError("Company manifest is missing.")
        try:
            metadata = json.loads(row["metadata"])
            _identity(metadata["company_id"])
            _revision(row["generation"])
            closed = date.fromisoformat(row["closed_through"]) if row["closed_through"] else None
        except (ValueError, TypeError, KeyError) as error:
            raise CompanyFormatError("Invalid company manifest.") from error
        payload = bytes(row["native_payload"])
        key = self._key_for(metadata)
        if key is not None:
            try:
                payload = encryption.decrypt(payload, key)
            except encryption.EncryptionError as error:
                raise CompanyFormatError(f"Native payload cannot be decrypted: {error}") from None
        if _payload(payload) != row["payload_hash"]:
            raise CompanyFormatError("Native payload checksum mismatch.")
        return CompanySnapshot(metadata, row["generation"], payload, row["payload_hash"], closed)

    def read(self):
        with self._connection() as connection:
            return self._snapshot(connection)

    @contextmanager
    def _write(self):
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                yield connection
                connection.commit()
            except BaseException:
                connection.rollback()
                raise

    def get_receipt(self, command_id, request_hash):
        command_id = _identity(command_id)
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

    def publish(self, *, expected_generation, command_id, request_hash, native_payload,
                native_transaction_id, actor, posted_on, draft_id=None, draft_revision=None):
        _revision(expected_generation)
        command_id = _identity(command_id)
        _identity(native_transaction_id)
        _actor(actor)
        if not isinstance(request_hash, str) or not re.fullmatch("[0-9a-f]{64}", request_hash):
            raise ValueError("A canonical SHA-256 command hash is required.")
        if type(posted_on) is not date:
            raise ValueError("A calendar posting date is required.")
        digest = _payload(native_payload)
        with self._write() as connection:
            existing = self._receipt(connection, command_id, request_hash)
            if existing is not None:
                return existing
            before = self._snapshot(connection)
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
                               "WHERE singleton=1", (generation, self._stored_payload(before.metadata, native_payload), digest))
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

    def publish_account_change(self, *, expected_generation, command_id, request_hash, native_payload,
                               account_id, actor, action, move_records=None):
        """Publish one account create, edit, delete or merge. move_records(text) returns the records document
        to save in the same transaction, so a merge can never leave records pointing at a removed account. Same idempotency and generation rules as publish().
        The receipt keeps the affected account identity in its native_transaction_id field."""
        _revision(expected_generation)
        command_id = _identity(command_id)
        if not isinstance(account_id, str) or not re.fullmatch("[0-9a-f]{32}", account_id) or account_id == "0" * 32:
            raise ValueError("A native account identity is required.")
        _actor(actor)
        if action not in ("account.created", "account.updated", "account.deleted", "account.merged"):
            raise ValueError("Unknown account change action.")
        if not isinstance(request_hash, str) or not re.fullmatch("[0-9a-f]{64}", request_hash):
            raise ValueError("A canonical SHA-256 command hash is required.")
        digest = _payload(native_payload)
        with self._write() as connection:
            existing = self._receipt(connection, command_id, request_hash)
            if existing is not None:
                return existing
            before = self._snapshot(connection)
            if before.generation != expected_generation:
                raise RevisionConflict("Company changed; reload and validate again.")
            generation = before.generation + 1
            result = Receipt(command_id, generation, digest, account_id)
            connection.execute("UPDATE company_state SET generation=?,native_payload=?,payload_hash=? "
                               "WHERE singleton=1", (generation, self._stored_payload(before.metadata, native_payload), digest))
            connection.execute("INSERT INTO audit_events(action,actor,occurred_at,generation,"
                               "before_hash,after_hash,details) VALUES(?,?,?,?,?,?,?)",
                               (action, actor, _now(), generation, before.payload_hash, digest,
                                _json({"command_id": command_id, "account_id": account_id,
                                       "request_hash": request_hash})))
            connection.execute("INSERT INTO receipts VALUES(?,?,?)",
                               (command_id, request_hash, _json(result.__dict__)))
            if move_records is not None:
                row = self._records_row(connection)
                if row is not None:
                    self._write_records(connection, move_records(row["body"]), row["body"])
            return result

    def _write_records(self, connection, text, previous):
        """Write the records document inside an open transaction. Audit entries are never changed or removed."""
        audit_log.check_append_only(previous, text)
        key = self._connection_key(connection)
        stored = encryption.encrypt_text(text, key) if key is not None else text
        connection.execute("CREATE TABLE IF NOT EXISTS records (singleton INTEGER PRIMARY KEY "
                           "CHECK(singleton=1), body TEXT NOT NULL, body_hash TEXT NOT NULL)")
        connection.execute("INSERT OR REPLACE INTO records VALUES(1,?,?)",
                           (stored, hashlib.sha256(text.encode("utf-8")).hexdigest()))

    def publish_chart_import(self, *, expected_generation, command_id, request_hash, native_payload,
                             account_ids, actor):
        """Publish one chart import that created all named accounts in one native operation. Same
        idempotency and generation rules as publish(). The receipt keeps the comma-joined new account
        identities in its native_transaction_id field."""
        _revision(expected_generation)
        command_id = _identity(command_id)
        if (not isinstance(account_ids, (list, tuple)) or not account_ids
                or any(not isinstance(item, str) or not re.fullmatch("[0-9a-f]{32}", item)
                       or item == "0" * 32 for item in account_ids)
                or len(set(account_ids)) != len(account_ids)):
            raise ValueError("A list of new native account identities is required.")
        _actor(actor)
        if not isinstance(request_hash, str) or not re.fullmatch("[0-9a-f]{64}", request_hash):
            raise ValueError("A canonical SHA-256 command hash is required.")
        digest = _payload(native_payload)
        with self._write() as connection:
            existing = self._receipt(connection, command_id, request_hash)
            if existing is not None:
                return existing
            before = self._snapshot(connection)
            if before.generation != expected_generation:
                raise RevisionConflict("Company changed; reload and validate again.")
            generation = before.generation + 1
            result = Receipt(command_id, generation, digest, ",".join(account_ids))
            connection.execute("UPDATE company_state SET generation=?,native_payload=?,payload_hash=? "
                               "WHERE singleton=1", (generation, self._stored_payload(before.metadata, native_payload), digest))
            connection.execute("INSERT INTO audit_events(action,actor,occurred_at,generation,"
                               "before_hash,after_hash,details) VALUES(?,?,?,?,?,?,?)",
                               ("account.imported", actor, _now(), generation, before.payload_hash, digest,
                                _json({"command_id": command_id, "account_ids": list(account_ids),
                                       "request_hash": request_hash})))
            connection.execute("INSERT INTO receipts VALUES(?,?,?)",
                               (command_id, request_hash, _json(result.__dict__)))
            return result

    def publish_audited_change(self, *, expected_generation, command_id, request_hash, native_payload,
                               native_transaction_id, actor, audit, groups=None):
        """Publish one edit or delete of a posted transaction. The native payload, the idempotency receipt,
        the legacy event row and the audit entry (records group "audit") commit in one transaction, so a failed
        audit write leaves the prior company state in place. audit carries action, transaction_id, before,
        after, reason and reconciled_touched; the store adds the UTC timestamp, actor and command ID."""
        _revision(expected_generation)
        command_id = _identity(command_id)
        _identity(native_transaction_id)
        _actor(actor)
        if not isinstance(audit, dict) or audit.get("transaction_id") != native_transaction_id:
            raise ValueError("Audit entry must name the changed transaction.")
        if not isinstance(request_hash, str) or not re.fullmatch("[0-9a-f]{64}", request_hash):
            raise ValueError("A canonical SHA-256 command hash is required.")
        digest = _payload(native_payload)
        with self._write() as connection:
            existing = self._receipt(connection, command_id, request_hash)
            if existing is not None:
                return existing
            before = self._snapshot(connection)
            if before.generation != expected_generation:
                raise RevisionConflict("Company changed; reload and validate again.")
            generation = before.generation + 1
            result = Receipt(command_id, generation, digest, native_transaction_id)
            current = self._records_row(connection)
            fields = {"actor": actor.strip(), "command_id": command_id, **audit}
            text, entry = audit_log.append_entry(None if current is None else current["body"], fields,
                                                 timestamp=_now())
            if groups:
                # Records groups changed by this same change (arap_links marked broken, saved postings edited or
                # removed) are written in the same records document, so they commit with the audit entry.
                if not set(groups) <= {"arap_links", "postings"}:
                    raise ValueError("Only the arap_links and postings groups can change with a transaction.")
                raw = json.loads(text)
                raw.update(groups)
                text = json.dumps(raw, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            digest_text = hashlib.sha256(text.encode("utf-8")).hexdigest()
            stored_text = self._stored_records(text, before.metadata)
            connection.execute("CREATE TABLE IF NOT EXISTS records (singleton INTEGER PRIMARY KEY "
                               "CHECK(singleton=1), body TEXT NOT NULL, body_hash TEXT NOT NULL)")
            connection.execute("INSERT OR REPLACE INTO records VALUES(1,?,?)", (stored_text, digest_text))
            connection.execute("UPDATE company_state SET generation=?,native_payload=?,payload_hash=? "
                               "WHERE singleton=1", (generation, self._stored_payload(before.metadata, native_payload), digest))
            connection.execute("INSERT INTO audit_events(action,actor,occurred_at,generation,"
                               "before_hash,after_hash,details) VALUES(?,?,?,?,?,?,?)",
                               (_TRANSACTION_EVENT[audit["action"]], actor.strip(), entry["timestamp"],
                                generation, before.payload_hash, digest,
                                _json({"command_id": command_id, "transaction_id": native_transaction_id,
                                       "audit_sequence": entry["sequence"], "request_hash": request_hash})))
            connection.execute("INSERT INTO receipts VALUES(?,?,?)",
                               (command_id, request_hash, _json(result.__dict__)))
            return result

    def publish_reconciliation(self, *, expected_generation, command_id, request_hash, native_payload,
                               account_id, actor, split_count, action="reconciliation.native_written"):
        """Publish one native reconciliation write. Same idempotency and generation rules as publish().
        The receipt keeps the reconciled account identity in its native_transaction_id field."""
        _revision(expected_generation)
        command_id = _identity(command_id)
        if not isinstance(account_id, str) or not re.fullmatch("[0-9a-f]{32}", account_id) or account_id == "0" * 32:
            raise ValueError("A native account identity is required.")
        _actor(actor)
        if type(split_count) is not int or split_count < 1:
            raise ValueError("A reconciliation needs at least one split.")
        if not isinstance(request_hash, str) or not re.fullmatch("[0-9a-f]{64}", request_hash):
            raise ValueError("A canonical SHA-256 command hash is required.")
        digest = _payload(native_payload)
        with self._write() as connection:
            existing = self._receipt(connection, command_id, request_hash)
            if existing is not None:
                return existing
            before = self._snapshot(connection)
            if before.generation != expected_generation:
                raise RevisionConflict("Company changed; reload and validate again.")
            generation = before.generation + 1
            result = Receipt(command_id, generation, digest, account_id)
            connection.execute("UPDATE company_state SET generation=?,native_payload=?,payload_hash=? "
                               "WHERE singleton=1", (generation, self._stored_payload(before.metadata, native_payload), digest))
            connection.execute("INSERT INTO audit_events(action,actor,occurred_at,generation,"
                               "before_hash,after_hash,details) VALUES(?,?,?,?,?,?,?)",
                               (action, actor, _now(), generation, before.payload_hash,
                                digest, _json({"command_id": command_id, "account_id": account_id,
                                               "split_count": split_count, "request_hash": request_hash})))
            connection.execute("INSERT INTO receipts VALUES(?,?,?)",
                               (command_id, request_hash, _json(result.__dict__)))
            return result

    def save_draft(self, draft_id, payload, expected_revision):
        _revision(expected_revision)
        if not isinstance(draft_id, str) or not draft_id.strip() or len(draft_id) > 128:
            raise ValueError("A nonempty draft ID of at most 128 characters is required.")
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
            key = self._connection_key(connection)
            stored = encryption.encrypt_text(encoded, key) if key is not None else encoded
            connection.execute("INSERT INTO drafts VALUES(?,?,?,?) ON CONFLICT(draft_id) "
                               "DO UPDATE SET revision=excluded.revision,payload=excluded.payload,"
                               "updated_at=excluded.updated_at", (draft_id, revision, stored, _now()))
            return revision

    def get_draft(self, draft_id):
        with self._connection() as connection:
            row = connection.execute("SELECT * FROM drafts WHERE draft_id=?", (draft_id,)).fetchone()
            if row is None:
                return None
            key = self._connection_key(connection)
            payload = row["payload"]
            if key is not None:
                try:
                    payload = encryption.decrypt_text(payload, key)
                except encryption.EncryptionError as error:
                    raise CompanyFormatError(f"Draft cannot be decrypted: {error}") from None
            return {"draft_id": row["draft_id"], "revision": row["revision"],
                    "payload": json.loads(payload), "updated_at": row["updated_at"]}

    def reopen_period(self, closed_through, *, actor, reason, expected_generation):
        """Move the period lock back to an earlier date, or remove it (None). The reason is kept in the audit."""
        _actor(actor)
        _revision(expected_generation)
        if closed_through is not None and type(closed_through) is not date:
            raise ValueError("Give an earlier lock date, or none to remove the lock.")
        if not str(reason).strip():
            raise ValueError("A reason is required.")
        with self._write() as connection:
            before = self._snapshot(connection)
            if before.generation != expected_generation:
                raise RevisionConflict("Company changed; reload before reopening.")
            if before.closed_through is None or (closed_through is not None and closed_through >= before.closed_through):
                raise ValueError("Give a date before the current lock, or none to remove it.")
            generation = before.generation + 1
            connection.execute("UPDATE company_state SET generation=?,closed_through=? WHERE singleton=1",
                               (generation, closed_through.isoformat() if closed_through else None))
            connection.execute("INSERT INTO audit_events(action,actor,occurred_at,generation,"
                               "before_hash,after_hash,details) VALUES(?,?,?,?,?,?,?)",
                               ("period.reopened", actor, _now(), generation, before.payload_hash,
                                before.payload_hash,
                                _json({"was": before.closed_through.isoformat(), "reason": str(reason).strip(),
                                       "closed_through": closed_through.isoformat() if closed_through else None})))
            return generation

    def close_period(self, closed_through, *, actor, expected_generation):
        _actor(actor)
        _revision(expected_generation)
        if type(closed_through) is not date:
            raise ValueError("A calendar lock date is required.")
        with self._write() as connection:
            before = self._snapshot(connection)
            if before.generation != expected_generation:
                raise RevisionConflict("Company changed; reload before closing.")
            if before.closed_through is not None and closed_through < before.closed_through:
                raise PeriodLocked("Reopening requires a separate approved workflow.")
            generation = before.generation + 1
            connection.execute("UPDATE company_state SET generation=?,closed_through=? WHERE singleton=1",
                               (generation, closed_through.isoformat()))
            connection.execute("INSERT INTO audit_events(action,actor,occurred_at,generation,"
                               "before_hash,after_hash,details) VALUES(?,?,?,?,?,?,?)",
                               ("period.closed", actor, _now(), generation, before.payload_hash, before.payload_hash,
                                _json({"closed_through": closed_through.isoformat()})))
            return generation

    def rekey(self, new_password):
        """Change an encrypted company's password: re-encrypt payload, records and drafts with a new
        key and header in one transaction. Requires the current key in this process. Bumps generation."""
        new_key, header = encryption.new_key(new_password)
        with self._write() as connection:
            before = self._snapshot(connection)
            old_key = self._key_for(before.metadata)
            if old_key is None:
                raise CompanyFormatError("Only an encrypted company file can change its password.")
            records_row = self._records_row(connection)
            records_text = None if records_row is None else records_row["body"]
            drafts = connection.execute("SELECT draft_id, payload FROM drafts").fetchall()
            plain_drafts = []
            for row in drafts:
                try:
                    plain_drafts.append((row["draft_id"], encryption.decrypt_text(row["payload"], old_key)))
                except encryption.EncryptionError as error:
                    raise CompanyFormatError(f"Draft cannot be decrypted: {error}") from None
            metadata = dict(before.metadata)
            metadata["encryption"] = header
            generation = before.generation + 1
            stored_payload = encryption.encrypt(before.native_payload, new_key)
            connection.execute("UPDATE company_state SET metadata=?,generation=?,native_payload=? WHERE singleton=1",
                               (_json(metadata), generation, stored_payload))
            if records_text is not None:
                connection.execute("UPDATE records SET body=? WHERE singleton=1",
                                   (encryption.encrypt_text(records_text, new_key),))
            for draft_id, plain in plain_drafts:
                connection.execute("UPDATE drafts SET payload=? WHERE draft_id=?",
                                   (encryption.encrypt_text(plain, new_key), draft_id))
            connection.execute("INSERT INTO audit_events(action,actor,occurred_at,generation,"
                               "before_hash,after_hash,details) VALUES(?,?,?,?,?,?,?)",
                               ("company.rekeyed", "company-security", _now(), generation, before.payload_hash,
                                before.payload_hash, _json({"algorithm": encryption.ALGORITHM})))
        self._key = new_key
        encryption.remember_key(self.path, new_key)
        return generation

    def rename(self, name, *, actor):
        """Change the company's display name. Its identity and book are unchanged."""
        name = str(name).strip()
        if not name or len(name) > 200:
            raise ValueError("A company name needs 1 to 200 characters.")
        with self._write() as connection:
            before = self._snapshot(connection)
            generation = before.generation + 1
            connection.execute("UPDATE company_state SET metadata=?,generation=? WHERE singleton=1",
                               (_json(dict(before.metadata, name=name)), generation))
            connection.execute("INSERT INTO audit_events(action,actor,occurred_at,generation,"
                               "before_hash,after_hash,details) VALUES(?,?,?,?,?,?,?)",
                               ("company.renamed", actor, _now(), generation, before.payload_hash,
                                before.payload_hash, _json({"from": before.metadata.get("name"), "to": name})))
        return generation

    def audit_events(self):
        with self._connection() as connection:
            return [dict(row) for row in connection.execute("SELECT * FROM audit_events ORDER BY sequence")]
