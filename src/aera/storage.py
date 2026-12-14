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

APPLICATION_ID = 0x41455241
FORMAT_VERSION = 3
UPGRADABLE_VERSIONS = (2,)
MAX_PAYLOAD = 256 * 1024 * 1024
MAX_ATTACHMENT = 50 * 1024 * 1024
MAX_RECORD = 1_048_576
RECORD_TYPE = re.compile(r"[a-z][a-z0-9_]{0,39}\Z")
RECORD_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")

# Format 3 adds application records beside the opaque native book. None of
# these tables holds posted balances: they hold reconciliation evidence,
# source documents, register metadata and proposals that still post through
# the native boundary.
V3_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS app_records (
        record_type TEXT NOT NULL, record_id TEXT NOT NULL, revision INTEGER NOT NULL,
        payload TEXT NOT NULL, retired INTEGER NOT NULL DEFAULT 0,
        updated_at TEXT NOT NULL, actor TEXT NOT NULL,
        PRIMARY KEY(record_type, record_id))""",
    """CREATE TABLE IF NOT EXISTS app_history (
        sequence INTEGER PRIMARY KEY AUTOINCREMENT, record_type TEXT NOT NULL,
        record_id TEXT NOT NULL, payload TEXT NOT NULL, recorded_at TEXT NOT NULL,
        actor TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS reconciliations (
        reconciliation_id TEXT PRIMARY KEY, account_id TEXT NOT NULL,
        statement_date TEXT NOT NULL, created_at TEXT NOT NULL, actor TEXT NOT NULL,
        content TEXT NOT NULL, content_hash TEXT NOT NULL, previous_hash TEXT)""",
    # A stored file keeps the name and kind it was first uploaded with, for the
    # audit trail. Each link carries its own kind and file name: identical
    # bytes are stored once but may be attached as different kinds of document.
    """CREATE TABLE IF NOT EXISTS attachments (
        attachment_id TEXT PRIMARY KEY, sha256 TEXT NOT NULL UNIQUE, filename TEXT NOT NULL,
        media_type TEXT NOT NULL, size INTEGER NOT NULL, kind TEXT NOT NULL,
        content BLOB NOT NULL, created_at TEXT NOT NULL, actor TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS attachment_links (
        link_id TEXT PRIMARY KEY, attachment_id TEXT NOT NULL REFERENCES attachments(attachment_id),
        entity_type TEXT NOT NULL, entity_id TEXT NOT NULL, kind TEXT NOT NULL,
        filename TEXT NOT NULL, note TEXT NOT NULL, created_at TEXT NOT NULL, actor TEXT NOT NULL, removed_at TEXT, removed_by TEXT)""",
    # Finished reconciliation reports and stored documents can never change.
    """CREATE TRIGGER IF NOT EXISTS reconciliations_no_update BEFORE UPDATE ON reconciliations
        BEGIN SELECT RAISE(ABORT, 'Reconciliation reports are immutable.'); END""",
    """CREATE TRIGGER IF NOT EXISTS reconciliations_no_delete BEFORE DELETE ON reconciliations
        BEGIN SELECT RAISE(ABORT, 'Reconciliation reports are immutable.'); END""",
    """CREATE TRIGGER IF NOT EXISTS attachments_no_update BEFORE UPDATE ON attachments
        BEGIN SELECT RAISE(ABORT, 'Stored documents are immutable.'); END""",
    """CREATE TRIGGER IF NOT EXISTS attachments_no_delete BEFORE DELETE ON attachments
        BEGIN SELECT RAISE(ABORT, 'Stored documents are immutable.'); END""",
    """CREATE TRIGGER IF NOT EXISTS app_history_no_update BEFORE UPDATE ON app_history
        BEGIN SELECT RAISE(ABORT, 'History entries are append-only.'); END""",
    """CREATE TRIGGER IF NOT EXISTS app_history_no_delete BEFORE DELETE ON app_history
        BEGIN SELECT RAISE(ABORT, 'History entries are append-only.'); END""",
)

class CompanyFormatError(ValueError):
    pass

class RevisionConflict(ValueError):
    pass

class IdempotencyConflict(ValueError):
    pass

class PeriodLocked(ValueError):
    pass

class ImmutableRecord(ValueError):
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

def _label(label, value, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit \
            or any(ord(ch) < 32 for ch in value):
        raise ValueError(f"{label} must be 1 to {limit} printable characters.")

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
    def __init__(self, path):
        self.path = Path(path).absolute()
        if self.path.suffix.lower() != ".aera":
            raise ValueError("Company files must use the .aera extension.")

    @classmethod
    def create(cls, path, metadata, native_payload):
        store = cls(path)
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
            for statement in V3_SCHEMA:
                connection.execute(statement)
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
            _new_file(staged, store.path)
        finally:
            if connection is not None:
                connection.close()
            if staged.exists():
                staged.unlink()
        return store

    @contextmanager
    def _connection(self, *, upgrade=False):
        """Open the file. Reads never change it; a format-2 file is upgraded
        only for a write, after a verified copy of the old file is kept."""
        if not self.path.is_file():
            raise FileNotFoundError(self.path)
        uri = self.path.resolve().as_uri() + "?mode=rw"
        connection = sqlite3.connect(uri, uri=True, timeout=10, isolation_level=None)
        try:
            connection.row_factory = sqlite3.Row
            if connection.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID:
                raise CompanyFormatError("Unknown or unsupported Aera company format.")
            connection.execute("PRAGMA synchronous=FULL")
            connection.execute("PRAGMA foreign_keys=ON")
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version in UPGRADABLE_VERSIONS:
                if upgrade:
                    self._backup_before_upgrade(version)
                    self._upgrade(connection)
            elif version != FORMAT_VERSION:
                raise CompanyFormatError("Unknown or unsupported Aera company format.")
            yield connection
        finally:
            connection.close()

    def _backup_before_upgrade(self, version):
        """Keep one verified copy of the file as it was before the upgrade.

        It sits in the hidden backup folder under a name that rotation never
        prunes, so the older Aera release can still open it.
        """
        from .backups import BackupManager, _copy_database
        manager = BackupManager(self.path)
        manager._ensure_folder()
        target = manager.folder / f"{self.path.stem}.format{version}-before-upgrade.aera-backup"
        if target.exists():
            return target
        staged = manager.folder / f".{uuid4().hex}.partial"
        try:
            _copy_database(self.path, staged)
            os.replace(staged, target)
        finally:
            if staged.exists():
                staged.unlink()
        return target

    @staticmethod
    def _has_records(connection):
        """False for a format-2 file that has not been upgraded yet."""
        return connection.execute("PRAGMA user_version").fetchone()[0] == FORMAT_VERSION

    def _upgrade(self, connection):
        """Additive, transactional upgrade. A failure leaves the old format intact."""
        connection.execute("BEGIN IMMEDIATE")
        try:
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version in UPGRADABLE_VERSIONS:
                before = self._snapshot(connection)
                for statement in V3_SCHEMA:
                    connection.execute(statement)
                connection.execute(f"PRAGMA user_version={FORMAT_VERSION}")
                connection.execute("INSERT INTO audit_events(action,actor,occurred_at,generation,"
                                   "before_hash,after_hash,details) VALUES(?,?,?,?,?,?,?)",
                                   ("format.upgraded", "aera-format-upgrade", _now(), before.generation,
                                    before.payload_hash, before.payload_hash,
                                    _json({"from": version, "to": FORMAT_VERSION})))
            elif version != FORMAT_VERSION:
                raise CompanyFormatError("Unknown or unsupported Aera company format.")
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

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
        return CompanySnapshot(metadata, row["generation"], payload, row["payload_hash"], closed)

    def read(self):
        with self._connection() as connection:
            return self._snapshot(connection)

    @contextmanager
    def _write(self):
        with self._connection(upgrade=True) as connection:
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
            connection.execute("INSERT INTO drafts VALUES(?,?,?,?) ON CONFLICT(draft_id) "
                               "DO UPDATE SET revision=excluded.revision,payload=excluded.payload,"
                               "updated_at=excluded.updated_at", (draft_id, revision, encoded, _now()))
            return revision

    def get_draft(self, draft_id):
        with self._connection() as connection:
            row = connection.execute("SELECT * FROM drafts WHERE draft_id=?", (draft_id,)).fetchone()
            return None if row is None else {"draft_id": row["draft_id"], "revision": row["revision"],
                                             "payload": json.loads(row["payload"]), "updated_at": row["updated_at"]}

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

    def audit_events(self):
        with self._connection() as connection:
            return [dict(row) for row in connection.execute("SELECT * FROM audit_events ORDER BY sequence")]

    # ----- application records (format 3) -------------------------------
    def _audit(self, connection, action, actor, details):
        state = self._snapshot(connection)
        connection.execute("INSERT INTO audit_events(action,actor,occurred_at,generation,"
                           "before_hash,after_hash,details) VALUES(?,?,?,?,?,?,?)",
                           (action, actor, _now(), state.generation, state.payload_hash,
                            state.payload_hash, _json(details)))

    @staticmethod
    def _record_key(record_type, record_id):
        if not isinstance(record_type, str) or not RECORD_TYPE.fullmatch(record_type):
            raise ValueError("Record type must be a short lowercase identifier.")
        if not isinstance(record_id, str) or not RECORD_ID.fullmatch(record_id):
            raise ValueError("Record ID must be 1 to 128 letters, digits, dots, dashes or colons.")

    @staticmethod
    def _record_payload(payload):
        if not isinstance(payload, dict):
            raise ValueError("Record content must be a JSON object.")
        encoded = _json(payload)
        if len(encoded.encode("utf-8")) > MAX_RECORD:
            raise ValueError("Record exceeds the one-megabyte limit.")
        return encoded

    def put_record(self, record_type, record_id, payload, *, expected_revision, actor):
        """Save an application record with optimistic revision control."""
        self._record_key(record_type, record_id)
        _revision(expected_revision)
        _actor(actor)
        encoded = self._record_payload(payload)
        with self._write() as connection:
            row = connection.execute("SELECT revision,retired FROM app_records WHERE record_type=? "
                                     "AND record_id=?", (record_type, record_id)).fetchone()
            current = row["revision"] if row else 0
            if row is not None and row["retired"]:
                raise RevisionConflict("This record was retired; create a new record ID.")
            if current != expected_revision:
                raise RevisionConflict("Record changed; reload before saving.")
            revision = current + 1
            connection.execute("INSERT INTO app_records VALUES(?,?,?,?,0,?,?) "
                               "ON CONFLICT(record_type,record_id) DO UPDATE SET "
                               "revision=excluded.revision,payload=excluded.payload,"
                               "updated_at=excluded.updated_at,actor=excluded.actor",
                               (record_type, record_id, revision, encoded, _now(), actor))
            self._audit(connection, "record.saved", actor,
                        {"record_type": record_type, "record_id": record_id, "revision": revision,
                         "content_hash": hashlib.sha256(encoded.encode("utf-8")).hexdigest()})
            return revision

    def put_records(self, records, *, actor):
        """Save several application records in one transaction: all or none.

        ``records`` is a sequence of (record_type, record_id, payload,
        expected_revision). Every revision is checked before anything is
        written; any conflict rolls the whole write back. Returns the new
        revisions in the same order.
        """
        _actor(actor)
        if not isinstance(records, (list, tuple)) or not records:
            raise ValueError("At least one record is required.")
        prepared, keys = [], set()
        for entry in records:
            if not isinstance(entry, (list, tuple)) or len(entry) != 4:
                raise ValueError("Each record is (record_type, record_id, payload, expected_revision).")
            record_type, record_id, payload, expected_revision = entry
            self._record_key(record_type, record_id)
            _revision(expected_revision)
            if (record_type, record_id) in keys:
                raise ValueError(f"Record {record_type} {record_id} is given twice.")
            keys.add((record_type, record_id))
            prepared.append((record_type, record_id, self._record_payload(payload), expected_revision))
        with self._write() as connection:
            for record_type, record_id, _, expected_revision in prepared:
                row = connection.execute("SELECT revision,retired FROM app_records WHERE record_type=? "
                                         "AND record_id=?", (record_type, record_id)).fetchone()
                if row is not None and row["retired"]:
                    raise RevisionConflict(f"Record {record_type} {record_id} was retired; "
                                           "create a new record ID. Nothing was saved.")
                current = row["revision"] if row else 0
                if current != expected_revision:
                    if expected_revision == 0:
                        raise RevisionConflict(f"Record {record_type} {record_id} already exists; "
                                               "nothing was saved.")
                    raise RevisionConflict(f"Record {record_type} {record_id} changed; reload before "
                                           "saving. Nothing was saved.")
            revisions = []
            for record_type, record_id, encoded, expected_revision in prepared:
                revision = expected_revision + 1
                connection.execute("INSERT INTO app_records VALUES(?,?,?,?,0,?,?) "
                                   "ON CONFLICT(record_type,record_id) DO UPDATE SET "
                                   "revision=excluded.revision,payload=excluded.payload,"
                                   "updated_at=excluded.updated_at,actor=excluded.actor",
                                   (record_type, record_id, revision, encoded, _now(), actor))
                self._audit(connection, "record.saved", actor,
                            {"record_type": record_type, "record_id": record_id, "revision": revision,
                             "content_hash": hashlib.sha256(encoded.encode("utf-8")).hexdigest()})
                revisions.append(revision)
            return revisions

    def retire_record(self, record_type, record_id, *, expected_revision, actor):
        """Hide a record from active use. Its content and history are kept."""
        self._record_key(record_type, record_id)
        _revision(expected_revision)
        _actor(actor)
        with self._write() as connection:
            row = connection.execute("SELECT revision,retired FROM app_records WHERE record_type=? "
                                     "AND record_id=?", (record_type, record_id)).fetchone()
            if row is None or row["retired"] or row["revision"] != expected_revision:
                raise RevisionConflict("Record changed or was not found; reload first.")
            connection.execute("UPDATE app_records SET retired=1,revision=revision+1,updated_at=?,actor=? "
                               "WHERE record_type=? AND record_id=?", (_now(), actor, record_type, record_id))
            self._audit(connection, "record.retired", actor,
                        {"record_type": record_type, "record_id": record_id})
            return expected_revision + 1

    @staticmethod
    def _record_row(row):
        return {"record_type": row["record_type"], "record_id": row["record_id"],
                "revision": row["revision"], "payload": json.loads(row["payload"]),
                "retired": bool(row["retired"]), "updated_at": row["updated_at"], "actor": row["actor"]}

    def get_record(self, record_type, record_id):
        self._record_key(record_type, record_id)
        with self._connection() as connection:
            if not self._has_records(connection):
                return None
            row = connection.execute("SELECT * FROM app_records WHERE record_type=? AND record_id=?",
                                     (record_type, record_id)).fetchone()
            return None if row is None else self._record_row(row)

    def list_records(self, record_type, *, include_retired=False):
        self._record_key(record_type, "x")
        with self._connection() as connection:
            if not self._has_records(connection):
                return []
            rows = connection.execute("SELECT * FROM app_records WHERE record_type=? ORDER BY record_id",
                                      (record_type,)).fetchall()
            return [self._record_row(r) for r in rows if include_retired or not r["retired"]]

    def append_history(self, record_type, record_id, payload, *, actor):
        """Append-only history, such as market values. Entries never change."""
        self._record_key(record_type, record_id)
        _actor(actor)
        encoded = self._record_payload(payload)
        with self._write() as connection:
            cursor = connection.execute("INSERT INTO app_history(record_type,record_id,payload,recorded_at,actor) "
                                        "VALUES(?,?,?,?,?)", (record_type, record_id, encoded, _now(), actor))
            self._audit(connection, "history.appended", actor,
                        {"record_type": record_type, "record_id": record_id, "sequence": cursor.lastrowid})
            return cursor.lastrowid

    def list_history(self, record_type, record_id=None):
        self._record_key(record_type, record_id or "x")
        with self._connection() as connection:
            if not self._has_records(connection):
                return []
            if record_id is None:
                rows = connection.execute("SELECT * FROM app_history WHERE record_type=? ORDER BY sequence",
                                          (record_type,)).fetchall()
            else:
                rows = connection.execute("SELECT * FROM app_history WHERE record_type=? AND record_id=? "
                                          "ORDER BY sequence", (record_type, record_id)).fetchall()
            return [{"sequence": r["sequence"], "record_type": r["record_type"], "record_id": r["record_id"],
                     "payload": json.loads(r["payload"]), "recorded_at": r["recorded_at"],
                     "actor": r["actor"]} for r in rows]

    # ----- immutable reconciliation reports --------------------------------
    def add_reconciliation(self, content, *, actor):
        """Store a finished reconciliation. Reports are chained by hash per account."""
        _actor(actor)
        if not isinstance(content, dict):
            raise ValueError("Reconciliation content must be an object.")
        reconciliation_id = _identity(content.get("reconciliation_id"))
        account_id = content.get("account_id")
        statement_date = content.get("statement_date")
        if not isinstance(account_id, str) or not account_id:
            raise ValueError("Reconciliation needs an account ID.")
        if not isinstance(statement_date, str):
            raise ValueError("Reconciliation needs a statement date.")
        date.fromisoformat(statement_date)
        with self._write() as connection:
            last = connection.execute("SELECT statement_date,content_hash FROM reconciliations WHERE account_id=? "
                                      "ORDER BY statement_date DESC, created_at DESC LIMIT 1",
                                      (account_id,)).fetchone()
            if last is not None and statement_date <= last["statement_date"]:
                raise ImmutableRecord("A later or equal statement date is already reconciled for this account.")
            previous = last["content_hash"] if last is not None else None
            if content.get("previous_hash") != previous:
                raise RevisionConflict("Another reconciliation finished first; prepare it again.")
            encoded = self._record_payload(content)
            digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
            connection.execute("INSERT INTO reconciliations VALUES(?,?,?,?,?,?,?,?)",
                               (reconciliation_id, account_id, statement_date, _now(), actor,
                                encoded, digest, previous))
            self._audit(connection, "reconciliation.finished", actor,
                        {"reconciliation_id": reconciliation_id, "account_id": account_id,
                         "statement_date": statement_date, "content_hash": digest})
            return digest

    def list_reconciliations(self, account_id=None):
        with self._connection() as connection:
            if not self._has_records(connection):
                return []
            if account_id is None:
                rows = connection.execute("SELECT * FROM reconciliations ORDER BY account_id, statement_date").fetchall()
            else:
                rows = connection.execute("SELECT * FROM reconciliations WHERE account_id=? ORDER BY statement_date",
                                          (account_id,)).fetchall()
            result = []
            for row in rows:
                if hashlib.sha256(row["content"].encode("utf-8")).hexdigest() != row["content_hash"]:
                    raise CompanyFormatError("A reconciliation report failed its integrity check.")
                result.append({"content": json.loads(row["content"]), "content_hash": row["content_hash"],
                               "previous_hash": row["previous_hash"], "created_at": row["created_at"],
                               "actor": row["actor"]})
            return result

    # ----- source documents --------------------------------------------------
    def add_attachment(self, content, *, filename, media_type, kind, actor):
        _actor(actor)
        if not isinstance(content, bytes) or not 0 < len(content) <= MAX_ATTACHMENT:
            raise ValueError("A nonempty document of at most 50 MB is required.")
        for label, value, limit in (("File name", filename, 255), ("Media type", media_type, 127),
                                    ("Document kind", kind, 40)):
            _label(label, value, limit)
        digest = hashlib.sha256(content).hexdigest()
        with self._write() as connection:
            row = connection.execute("SELECT attachment_id FROM attachments WHERE sha256=?", (digest,)).fetchone()
            if row is not None:
                return row["attachment_id"], False
            attachment_id = str(uuid4())
            connection.execute("INSERT INTO attachments VALUES(?,?,?,?,?,?,?,?,?)",
                               (attachment_id, digest, filename, media_type, len(content), kind,
                                content, _now(), actor))
            self._audit(connection, "attachment.added", actor,
                        {"attachment_id": attachment_id, "sha256": digest, "kind": kind, "size": len(content)})
            return attachment_id, True

    def get_attachment(self, attachment_id):
        with self._connection() as connection:
            if not self._has_records(connection):
                return None
            row = connection.execute("SELECT * FROM attachments WHERE attachment_id=?", (attachment_id,)).fetchone()
            if row is None:
                return None
            content = bytes(row["content"])
            if hashlib.sha256(content).hexdigest() != row["sha256"]:
                raise CompanyFormatError("A stored document failed its integrity check.")
            return {"attachment_id": row["attachment_id"], "sha256": row["sha256"], "filename": row["filename"],
                    "media_type": row["media_type"], "size": row["size"], "kind": row["kind"],
                    "content": content, "created_at": row["created_at"], "actor": row["actor"]}

    def link_attachment(self, attachment_id, entity_type, entity_id, *, kind, filename, actor, note=""):
        """Link a stored document to an entity as a given kind, under a given name.

        An active link of the same document to the same entity with the same
        kind is returned as is; a different kind makes a new link.
        """
        _actor(actor)
        self._record_key(entity_type, entity_id)
        _label("Document kind", kind, 40)
        _label("File name", filename, 255)
        if not isinstance(note, str) or len(note) > 500:
            raise ValueError("Link note must be text of at most 500 characters.")
        with self._write() as connection:
            if connection.execute("SELECT 1 FROM attachments WHERE attachment_id=?", (attachment_id,)).fetchone() is None:
                raise ValueError("Document was not found.")
            active = connection.execute("SELECT link_id FROM attachment_links WHERE attachment_id=? AND entity_type=? "
                                        "AND entity_id=? AND kind=? AND removed_at IS NULL",
                                        (attachment_id, entity_type, entity_id, kind)).fetchone()
            if active is not None:
                return active["link_id"]
            link_id = str(uuid4())
            connection.execute("INSERT INTO attachment_links(link_id,attachment_id,entity_type,entity_id,"
                               "kind,filename,note,created_at,actor) VALUES(?,?,?,?,?,?,?,?,?)",
                               (link_id, attachment_id, entity_type, entity_id, kind, filename, note,
                                _now(), actor))
            self._audit(connection, "attachment.linked", actor,
                        {"link_id": link_id, "attachment_id": attachment_id,
                         "entity_type": entity_type, "entity_id": entity_id, "kind": kind})
            return link_id

    def unlink_attachment(self, link_id, *, actor):
        """Detach a document. The document and the link history are kept."""
        _actor(actor)
        with self._write() as connection:
            changed = connection.execute("UPDATE attachment_links SET removed_at=?,removed_by=? "
                                         "WHERE link_id=? AND removed_at IS NULL", (_now(), actor, link_id)).rowcount
            if not changed:
                raise ValueError("Active document link was not found.")
            self._audit(connection, "attachment.unlinked", actor, {"link_id": link_id})

    def attachment_links(self, *, entity_type=None, entity_id=None, attachment_id=None, include_removed=False):
        """Links with their own kind and filename. The stored file's first-upload
        name and kind are given as stored_filename and stored_kind, for audit only."""
        clauses, values = [], []
        for column, value in (("l.entity_type", entity_type), ("l.entity_id", entity_id),
                              ("l.attachment_id", attachment_id)):
            if value is not None:
                clauses.append(column + "=?")
                values.append(value)
        if not include_removed:
            clauses.append("l.removed_at IS NULL")
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        with self._connection() as connection:
            if not self._has_records(connection):
                return []
            rows = connection.execute("SELECT l.*, a.media_type, a.size, a.sha256, a.filename AS stored_filename, "
                                      "a.kind AS stored_kind "
                                      "FROM attachment_links l JOIN attachments a USING(attachment_id)" + where +
                                      " ORDER BY l.created_at, l.link_id", values).fetchall()
            return [dict(row) for row in rows]
