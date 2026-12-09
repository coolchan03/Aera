"""Review-only import inbox; approved rows must later use the posting boundary."""
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from enum import Enum
import csv
from html import unescape
import io
import json
import re
import sqlite3
import xml.etree.ElementTree as ET
from zipfile import BadZipFile, ZipFile
from io import BytesIO
from types import MappingProxyType
from collections.abc import Mapping
from contextlib import closing
from uuid import NAMESPACE_URL, UUID, uuid5

from .provenance import Availability, SourceRecord, content_hash
from .models import PostingCommand, SplitInput
from .storage import Receipt
from .matching import MatchError, review_match as review_import_match
from datetime import date, datetime, timezone


def _freeze_value(value):
    if isinstance(value, Mapping):
        return MappingProxyType({key: _freeze_value(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_value(item) for item in value)
    if isinstance(value, set):
        return frozenset(_freeze_value(item) for item in value)
    return value


class ImportStatus(str, Enum):
    REVIEW = "review"
    DUPLICATE = "duplicate"
    CONFLICT = "conflict"


class ImportDecision(str, Enum):
    ACCEPT = "accept"
    REJECT = "reject"


@dataclass(frozen=True)
class ImportRow:
    row_number: int
    values: MappingProxyType
    row_hash: str

    def __post_init__(self):
        if not isinstance(self.values, Mapping):
            raise ValueError("Import row values must be a mapping.")
        object.__setattr__(self, "values", _freeze_value(self.values))


@dataclass(frozen=True)
class ImportBatch:
    source: SourceRecord
    rows: tuple[ImportRow, ...]
    status: ImportStatus
    original_source_hash: str | None = None
    recognition: MappingProxyType | None = None

    def __post_init__(self):
        if not isinstance(self.rows, (tuple, list)):
            raise ValueError("Import batch rows must be a sequence.")
        object.__setattr__(self, "rows", tuple(self.rows))
        if self.recognition is not None:
            if not isinstance(self.recognition, Mapping):
                raise ValueError("Import recognition evidence must be a mapping.")
            object.__setattr__(self, "recognition", _freeze_value(self.recognition))


@dataclass(frozen=True)
class RowDecision:
    source_hash: str
    row_hash: str
    action: ImportDecision
    actor: str


def _row_hash(row_number, values):
    """Hash row content together with its source position for unique review identity."""
    return content_hash({"row_number": row_number, "values": dict(values)})


class SQLiteImportMappingStore:
    """Persist reusable import-column templates for one company or user scope."""

    def __init__(self, path):
        try:
            self._path = str(path)
            if not self._path.strip():
                raise ValueError
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    connection.execute(
                        "CREATE TABLE IF NOT EXISTS import_mappings ("
                        "name TEXT PRIMARY KEY, payload_hash TEXT NOT NULL, payload TEXT NOT NULL)"
                    )
        except (OSError, sqlite3.Error, TypeError, ValueError) as error:
            raise ValueError("Durable import-mapping storage could not be opened.") from error

    def load(self):
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                rows = connection.execute(
                    "SELECT name, payload_hash, payload FROM import_mappings ORDER BY name").fetchall()
            mappings = {}
            for name, digest, payload in rows:
                mapping = json.loads(payload)
                if content_hash(mapping) != digest:
                    raise ValueError("Durable import mapping failed its integrity check.")
                mappings[name] = mapping
            return mappings
        except ValueError:
            raise
        except (sqlite3.Error, json.JSONDecodeError, TypeError) as error:
            raise ValueError("Durable import mappings could not be read.") from error

    def save(self, name, mapping):
        payload = json.dumps(mapping, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        digest = content_hash(mapping)
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    connection.execute(
                        "INSERT INTO import_mappings(name, payload_hash, payload) VALUES (?, ?, ?)",
                        (name, digest, payload))
        except sqlite3.IntegrityError as error:
            raise ValueError("Mapping name already exists in durable storage.") from error
        except sqlite3.Error as error:
            raise ValueError("Import mapping could not be saved.") from error


class SQLiteImportBatchStore:
    """Persist imported rows and review decisions with canonical payload hashes."""

    def __init__(self, path):
        self._path = str(path)
        if not self._path.strip():
            raise ValueError("A durable import-batch path is required.")
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    connection.execute("CREATE TABLE IF NOT EXISTS import_batches "
                                       "(source_hash TEXT PRIMARY KEY, payload_hash TEXT NOT NULL, payload TEXT NOT NULL)")
                    connection.execute("CREATE TABLE IF NOT EXISTS import_decisions "
                                       "(source_hash TEXT NOT NULL, row_hash TEXT NOT NULL, payload_hash TEXT NOT NULL, "
                                       "payload TEXT NOT NULL, PRIMARY KEY(source_hash, row_hash))")
                    connection.execute("CREATE TABLE IF NOT EXISTS import_match_reviews "
                                       "(review_id TEXT PRIMARY KEY, selected_id TEXT UNIQUE, payload_hash TEXT NOT NULL, payload TEXT NOT NULL)")
                    connection.execute("CREATE TABLE IF NOT EXISTS import_postings "
                                       "(source_hash TEXT NOT NULL, row_hash TEXT NOT NULL, payload_hash TEXT NOT NULL, "
                                       "payload TEXT NOT NULL, PRIMARY KEY(source_hash, row_hash))")
                    connection.execute("CREATE TABLE IF NOT EXISTS import_reversals "
                                       "(source_hash TEXT PRIMARY KEY, payload_hash TEXT NOT NULL, payload TEXT NOT NULL)")
                    connection.execute("CREATE TABLE IF NOT EXISTS import_reversal_receipts "
                                       "(source_hash TEXT NOT NULL, reversal_id TEXT NOT NULL, row_hash TEXT NOT NULL, "
                                       "payload_hash TEXT NOT NULL, payload TEXT NOT NULL, "
                                       "PRIMARY KEY(source_hash, reversal_id, row_hash))")
                    connection.execute("CREATE TABLE IF NOT EXISTS import_statement_checks "
                                       "(check_id TEXT PRIMARY KEY, payload_hash TEXT NOT NULL, payload TEXT NOT NULL)")
        except (OSError, sqlite3.Error) as error:
            raise ValueError("Durable import-batch storage could not be opened.") from error

    @staticmethod
    def _batch_payload(batch):
        return {"source": {"source_id": batch.source.source_id, "source_type": batch.source.source_type,
                           "content_hash": batch.source.content_hash,
                           "captured_at": batch.source.captured_at.isoformat(),
                           "availability": batch.source.availability.value, "reason": batch.source.reason},
                "status": batch.status.value, "original_source_hash": batch.original_source_hash,
                "recognition": dict(batch.recognition) if batch.recognition is not None else None,
                "rows": [{"row_number": row.row_number, "values": dict(row.values),
                          "row_hash": row.row_hash} for row in batch.rows]}

    @staticmethod
    def _posting_command_id(source_hash, row_hash, company_id):
        return str(uuid5(NAMESPACE_URL,
                         f"aera-import-posting:{source_hash}:{row_hash}:{company_id}"))

    def load(self):
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                batches = connection.execute("SELECT source_hash, payload_hash, payload FROM import_batches ORDER BY rowid").fetchall()
                decisions = connection.execute("SELECT source_hash, row_hash, payload_hash, payload FROM import_decisions ORDER BY rowid").fetchall()
                matches = connection.execute("SELECT review_id, selected_id, payload_hash, payload FROM import_match_reviews ORDER BY rowid").fetchall()
                postings = connection.execute("SELECT source_hash, row_hash, payload_hash, payload FROM import_postings ORDER BY rowid").fetchall()
                reversals = connection.execute("SELECT source_hash, payload_hash, payload FROM import_reversals ORDER BY rowid").fetchall()
                reversal_receipts = connection.execute("SELECT source_hash, reversal_id, row_hash, payload_hash, payload FROM import_reversal_receipts ORDER BY rowid").fetchall()
                statement_checks = connection.execute("SELECT check_id, payload_hash, payload FROM import_statement_checks ORDER BY rowid").fetchall()
            restored = []
            for source_hash, digest, payload in batches:
                raw = json.loads(payload)
                if content_hash(raw) != digest or raw["source"]["content_hash"] != source_hash:
                    raise ValueError("Durable import batch failed its integrity check.")
                source_data = raw["source"]
                source = SourceRecord(source_data["source_id"], source_data["source_type"],
                                      source_data["content_hash"], datetime.fromisoformat(source_data["captured_at"]),
                                      Availability(source_data["availability"]), source_data["reason"])
                rows = tuple(ImportRow(item["row_number"], item["values"], item["row_hash"])
                             for item in raw["rows"])
                if any(row.row_hash != _row_hash(row.row_number, row.values) for row in rows):
                    raise ValueError("Durable import row failed its integrity check.")
                restored.append(ImportBatch(source, rows, ImportStatus(raw["status"]),
                                            raw["original_source_hash"], raw.get("recognition")))
            restored_decisions = []
            for source_hash, row_hash, digest, payload in decisions:
                raw = json.loads(payload)
                if content_hash(raw) != digest or raw["source_hash"] != source_hash or raw["row_hash"] != row_hash:
                    raise ValueError("Durable import decision failed its integrity check.")
                restored_decisions.append(RowDecision(source_hash, row_hash,
                                                       ImportDecision(raw["action"]), raw["actor"]))
            valid_rows = {(batch.source.content_hash, row.row_hash)
                          for batch in restored for row in batch.rows}
            accepted_rows = {(decision.source_hash, decision.row_hash)
                             for decision in restored_decisions
                             if decision.action is ImportDecision.ACCEPT}
            if any((decision.source_hash, decision.row_hash) not in valid_rows
                   for decision in restored_decisions):
                raise ValueError("Durable import decision references an unknown row.")
            restored_matches = {}
            selected_ids = {}
            valid_sources = {batch.source.content_hash for batch in restored}
            for review_id, selected_id, digest, payload in matches:
                raw = json.loads(payload)
                if (content_hash(raw) != digest or raw["review_id"] != review_id or
                        raw["selected_id"] != selected_id or raw["source_hash"] not in valid_sources):
                    raise ValueError("Durable import match review failed its integrity check.")
                if (raw["source_hash"], raw["row_hash"]) not in valid_rows:
                    raise ValueError("Durable import match review references an unknown row.")
                raw["candidate_ids"] = tuple(raw["candidate_ids"])
                if selected_id is not None:
                    if selected_id not in raw["candidate_ids"] or selected_id in selected_ids:
                        raise ValueError("Durable import match selection is invalid or duplicated.")
                    selected_ids[selected_id] = review_id
                restored_matches[review_id] = raw
            restored_postings = {}
            for source_hash, row_hash, digest, payload in postings:
                raw = json.loads(payload)
                if (content_hash(raw) != digest or raw["source_hash"] != source_hash or
                        raw["row_hash"] != row_hash or (source_hash, row_hash) not in valid_rows):
                    raise ValueError("Durable import posting failed its integrity check.")
                command_data = raw["command"]
                command = PostingCommand(command_data["command_id"], command_data["company_id"],
                                         command_data["posted_on"], command_data["currency"],
                                         command_data["description"],
                                         tuple(SplitInput(item["account_id"], item["value"], item["memo"])
                                               for item in command_data["splits"]), command_data["kind"])
                receipt = Receipt(**raw["receipt"])
                if (receipt.command_id != command.command_id or type(receipt.generation) is not int or
                        receipt.generation < 1 or not re.fullmatch(r"[0-9a-f]{64}", receipt.payload_hash) or
                        command.command_id != self._posting_command_id(source_hash, row_hash, command.company_id)):
                    raise ValueError("Durable import posting receipt does not match its command.")
                try:
                    if UUID(receipt.native_transaction_id).int == 0:
                        raise ValueError
                except (ValueError, TypeError, AttributeError) as error:
                    raise ValueError("Durable import posting receipt has an invalid transaction identity.") from error
                restored_postings[(source_hash, row_hash)] = (command, receipt)
            restored_reversals = []
            restored_reversal_rows = {}
            reversed_sources = set()
            for source_hash, digest, payload in reversals:
                raw = json.loads(payload)
                if (content_hash(raw) != digest or raw["source_hash"] != source_hash or
                        source_hash not in valid_sources or
                        any((source_hash, row_hash) not in valid_rows or
                            (source_hash, row_hash) not in accepted_rows or
                            (source_hash, row_hash) not in restored_postings
                            for row_hash in raw["row_hashes"])):
                    raise ValueError("Durable import reversal failed its integrity check.")
                key = (source_hash, raw["reversal_id"])
                restored_reversal_rows[key] = tuple(raw["row_hashes"])
                restored_reversals.append({"source_hash": source_hash, "actor": raw["actor"],
                                           "reversal_id": raw["reversal_id"],
                                           "sequence": raw["sequence"], "completed": raw["completed"],
                                           "reversal_date": raw["reversal_date"]})
                if raw["completed"]:
                    reversed_sources.add(source_hash)
            restored_reversal_receipts = {}
            for source_hash, reversal_id, row_hash, digest, payload in reversal_receipts:
                raw = json.loads(payload)
                if (content_hash(raw) != digest or raw["source_hash"] != source_hash or
                        raw["reversal_id"] != reversal_id or raw["row_hash"] != row_hash or
                        row_hash not in restored_reversal_rows.get((source_hash, reversal_id), ())):
                    raise ValueError("Durable import reversal receipt failed its integrity check.")
                receipt = Receipt(**raw["receipt"])
                original = restored_postings[(source_hash, row_hash)][0]
                expected_id = str(uuid5(NAMESPACE_URL,
                                        f"aera-import-reversal:{source_hash}:{reversal_id}:"
                                        f"{row_hash}:{original.company_id}"))
                if (receipt.command_id != expected_id or type(receipt.generation) is not int or receipt.generation < 1 or
                        not re.fullmatch(r"[0-9a-f]{64}", receipt.payload_hash)):
                    raise ValueError("Durable import reversal receipt is malformed.")
                try:
                    if UUID(receipt.native_transaction_id).int == 0:
                        raise ValueError
                except (ValueError, TypeError, AttributeError) as error:
                    raise ValueError("Durable import reversal receipt has an invalid transaction identity.") from error
                restored_reversal_receipts[(source_hash, reversal_id, row_hash)] = receipt
            if any(record["completed"] and any(
                    (record["source_hash"], record["reversal_id"], row_hash) not in restored_reversal_receipts
                    for row_hash in restored_reversal_rows[(record["source_hash"], record["reversal_id"])])
                   for record in restored_reversals):
                raise ValueError("Completed durable import reversal has missing receipts.")
            restored_statement_checks = []
            batch_by_source = {batch.source.content_hash: batch for batch in restored}
            for check_id, digest, payload in statement_checks:
                raw = json.loads(payload)
                expected_check_id = content_hash({
                    "source_hash": raw.get("source_hash"),
                    "statement_source_hash": raw.get("statement_source_hash"),
                    "account_id": raw.get("account_id"),
                    "period_start": raw.get("period_start"),
                    "period_end": raw.get("period_end")})
                if (content_hash(raw) != digest or raw["check_id"] != check_id or
                        raw["source_hash"] not in valid_sources or
                        raw["statement_source_hash"] not in valid_sources or
                        expected_check_id != check_id or
                        any((raw["source_hash"], row_hash) not in valid_rows
                            for row_hash in raw["row_hashes"])):
                    raise ValueError("Durable import statement check failed its integrity check.")
                period_start = date.fromisoformat(raw["period_start"])
                period_end = date.fromisoformat(raw["period_end"])
                activity = batch_by_source[raw["source_hash"]]
                rows_by_hash = {row.row_hash: row for row in activity.rows}
                selected_rows = [rows_by_hash[row_hash] for row_hash in raw["row_hashes"]]
                if any(not period_start <= date.fromisoformat(row.values["date"].strip()) <= period_end
                       for row in selected_rows):
                    raise ValueError("Durable statement check includes activity outside its period.")
                try:
                    imported = sum((Decimal(row.values["amount"]) for row in selected_rows), Decimal("0"))
                    expected = Decimal(raw["ending_balance"]) - Decimal(raw["beginning_balance"])
                    difference = imported - expected
                    if (not imported.is_finite() or not expected.is_finite() or
                            raw["imported_change"] != format(imported, "f") or
                            raw["expected_change"] != format(expected, "f") or
                            raw["difference"] != format(difference, "f") or
                            raw["status"] != ("tied" if difference == 0 else "discrepancy")):
                        raise ValueError("Durable statement check does not reconcile to its imported rows.")
                except (InvalidOperation, KeyError, ValueError) as error:
                    raise ValueError("Durable statement check contains invalid accounting values.") from error
                restored_statement_checks.append(raw)
            return (restored, restored_decisions, restored_matches, restored_postings,
                    restored_reversals, restored_reversal_rows, restored_reversal_receipts,
                    reversed_sources, restored_statement_checks)
        except ValueError:
            raise
        except (sqlite3.Error, json.JSONDecodeError, KeyError, TypeError) as error:
            raise ValueError("Durable import batches could not be read.") from error

    def save_batch(self, batch):
        raw = self._batch_payload(batch)
        payload = json.dumps(raw, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    connection.execute("BEGIN IMMEDIATE")
                    rows = connection.execute("SELECT source_hash, payload FROM import_batches").fetchall()
                    for source_hash, stored_payload in rows:
                        stored = json.loads(stored_payload)
                        stored_source = stored["source"]
                        if source_hash == batch.source.content_hash:
                            return ImportStatus.DUPLICATE
                        if stored_source["source_id"] == batch.source.source_id:
                            return ImportStatus.CONFLICT
                    connection.execute("INSERT INTO import_batches VALUES (?, ?, ?)",
                                       (batch.source.content_hash, content_hash(raw), payload))
            return ImportStatus.REVIEW
        except sqlite3.Error as error:
            raise ValueError("Import batch could not be saved.") from error

    def replace_batch(self, batch):
        raw = self._batch_payload(batch)
        payload = json.dumps(raw, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    cursor = connection.execute("UPDATE import_batches SET payload_hash = ?, payload = ? WHERE source_hash = ?",
                                                (content_hash(raw), payload, batch.source.content_hash))
                    if cursor.rowcount != 1:
                        raise ValueError("Import batch was not found in durable storage.")
        except ValueError:
            raise
        except sqlite3.Error as error:
            raise ValueError("Import batch could not be updated.") from error

    def save_decision(self, decision):
        raw = {"source_hash": decision.source_hash, "row_hash": decision.row_hash,
               "action": decision.action.value, "actor": decision.actor}
        payload = json.dumps(raw, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    connection.execute("INSERT INTO import_decisions VALUES (?, ?, ?, ?)",
                                       (decision.source_hash, decision.row_hash, content_hash(raw), payload))
        except sqlite3.IntegrityError as error:
            raise ValueError("Import row decision already exists in durable storage.") from error
        except sqlite3.Error as error:
            raise ValueError("Import row decision could not be saved.") from error

    def save_match_review(self, record):
        raw = dict(record)
        raw["candidate_ids"] = list(raw["candidate_ids"])
        payload = json.dumps(raw, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    connection.execute("INSERT INTO import_match_reviews VALUES (?, ?, ?, ?)",
                                       (raw["review_id"], raw["selected_id"], content_hash(raw), payload))
        except sqlite3.IntegrityError as error:
            raise ValueError("Match review or selected candidate already exists in durable storage.") from error
        except sqlite3.Error as error:
            raise ValueError("Import match review could not be saved.") from error

    def save_posting(self, source_hash, row_hash, command, receipt):
        raw = {"source_hash": source_hash, "row_hash": row_hash,
               "command": {"command_id": command.command_id, "company_id": command.company_id,
                           "posted_on": command.posted_on, "currency": command.currency,
                           "description": command.description, "kind": command.kind,
                           "splits": [{"account_id": split.account_id, "value": str(split.value),
                                       "memo": split.memo} for split in command.splits]},
               "receipt": {"command_id": receipt.command_id, "generation": receipt.generation,
                           "payload_hash": receipt.payload_hash,
                           "native_transaction_id": receipt.native_transaction_id}}
        payload = json.dumps(raw, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    connection.execute("INSERT INTO import_postings VALUES (?, ?, ?, ?)",
                                       (source_hash, row_hash, content_hash(raw), payload))
        except sqlite3.IntegrityError as error:
            raise ValueError("Import posting already exists in durable storage.") from error
        except sqlite3.Error as error:
            raise ValueError("Import posting could not be saved.") from error

    def save_reversal(self, record):
        raw = dict(record)
        raw["row_hashes"] = list(raw["row_hashes"])
        payload = json.dumps(raw, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    prior = connection.execute("SELECT payload_hash, payload FROM import_reversals WHERE source_hash = ?",
                                               (raw["source_hash"],)).fetchone()
                    if prior is not None:
                        existing = json.loads(prior[1])
                        existing["completed"] = raw["completed"]
                        if existing != raw:
                            raise ValueError("Import reversal ID or reviewed rows changed after it started.")
                        return
                    connection.execute("INSERT INTO import_reversals VALUES (?, ?, ?)",
                                       (raw["source_hash"], content_hash(raw), payload))
        except ValueError:
            raise
        except sqlite3.IntegrityError as error:
            raise ValueError("Import reversal already exists in durable storage.") from error
        except sqlite3.Error as error:
            raise ValueError("Import reversal could not be saved.") from error

    def save_reversal_receipt(self, source_hash, reversal_id, row_hash, receipt):
        raw = {"source_hash": source_hash, "reversal_id": reversal_id, "row_hash": row_hash,
               "receipt": {"command_id": receipt.command_id, "generation": receipt.generation,
                           "payload_hash": receipt.payload_hash,
                           "native_transaction_id": receipt.native_transaction_id}}
        payload = json.dumps(raw, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    connection.execute("INSERT INTO import_reversal_receipts VALUES (?, ?, ?, ?, ?)",
                                       (source_hash, reversal_id, row_hash, content_hash(raw), payload))
        except sqlite3.IntegrityError as error:
            raise ValueError("Import reversal receipt already exists in durable storage.") from error
        except sqlite3.Error as error:
            raise ValueError("Import reversal receipt could not be saved.") from error

    def complete_reversal(self, source_hash, reversal_id):
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    row = connection.execute("SELECT payload FROM import_reversals WHERE source_hash = ?",
                                             (source_hash,)).fetchone()
                    if row is None:
                        raise ValueError("Import reversal was not found in durable storage.")
                    raw = json.loads(row[0])
                    if raw["reversal_id"] != reversal_id:
                        raise ValueError("Import reversal identity changed.")
                    raw["completed"] = True
                    payload = json.dumps(raw, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                    connection.execute("UPDATE import_reversals SET payload_hash = ?, payload = ? WHERE source_hash = ?",
                                       (content_hash(raw), payload, source_hash))
        except ValueError:
            raise
        except (sqlite3.Error, json.JSONDecodeError, KeyError) as error:
            raise ValueError("Import reversal completion could not be saved.") from error

    def save_statement_check(self, record):
        raw = dict(record)
        raw["row_hashes"] = list(raw["row_hashes"])
        payload = json.dumps(raw, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    prior = connection.execute("SELECT payload FROM import_statement_checks WHERE check_id = ?",
                                               (raw["check_id"],)).fetchone()
                    if prior is not None:
                        if json.loads(prior[0]) != raw:
                            raise ValueError("Statement source, balances, or imported activity changed for this check.")
                        return
                    connection.execute("INSERT INTO import_statement_checks VALUES (?, ?, ?)",
                                       (raw["check_id"], content_hash(raw), payload))
        except ValueError:
            raise
        except sqlite3.Error as error:
            raise ValueError("Statement completeness evidence could not be saved.") from error


class ImportInbox:
    def __init__(self, *, mapping_store=None, batch_store=None):
        if mapping_store is not None and not isinstance(mapping_store, SQLiteImportMappingStore):
            raise ValueError("Mapping storage must use SQLiteImportMappingStore.")
        if batch_store is not None and not isinstance(batch_store, SQLiteImportBatchStore):
            raise ValueError("Batch storage must use SQLiteImportBatchStore.")
        self._mapping_store = mapping_store
        self._batch_store = batch_store
        (self._batches, self._decisions, self._match_reviews, restored_postings,
         self._reversals, self._reversal_row_hashes, self._reversal_posting_receipts,
         self._reversed_sources, restored_statement_checks) = (
            batch_store.load() if batch_store else ([], [], {}, {}, [], {}, {}, set(), []))
        self._source_hashes = {batch.source.content_hash for batch in self._batches
                               if batch.status is ImportStatus.REVIEW}
        self._mappings = mapping_store.load() if mapping_store is not None else {}
        self._selected_match_ids = {record["selected_id"]: review_id
                                    for review_id, record in self._match_reviews.items()
                                    if record["selected_id"] is not None}
        self._posting_receipts = {key: value[1] for key, value in restored_postings.items()}
        self._posting_commands = {key: value[0] for key, value in restored_postings.items()}
        self._statement_checks = {item["check_id"]: item for item in restored_statement_checks}

    def _existing_source_status(self, source):
        if source.content_hash in self._source_hashes:
            return ImportStatus.DUPLICATE
        if any(batch.source.source_id == source.source_id and
               batch.source.content_hash != source.content_hash
               for batch in self._batches):
            return ImportStatus.CONFLICT
        return None

    def _append_batch(self, batch):
        if self._batch_store is not None and batch.status is ImportStatus.REVIEW:
            status = self._batch_store.save_batch(batch)
            if status is not ImportStatus.REVIEW:
                batch = replace(batch, rows=(), status=status)
        if batch.status is ImportStatus.REVIEW:
            self._source_hashes.add(batch.source.content_hash)
        self._batches.append(batch)
        return batch

    def _replace_last_batch(self, batch):
        if not self._batches:
            raise ValueError("There is no import batch to update.")
        if (self._batch_store is not None and self._batches[-1].status is ImportStatus.REVIEW
                and batch.status is ImportStatus.REVIEW):
            self._batch_store.replace_batch(batch)
        self._batches[-1] = batch
        return batch

    @property
    def batches(self):
        return tuple(self._batches)

    @property
    def mappings(self):
        return tuple(MappingProxyType({"name": name,
                                       "fields": MappingProxyType(dict(self._mappings[name]))})
                     for name in sorted(self._mappings))

    @property
    def decisions(self):
        return tuple(self._decisions)

    @property
    def match_reviews(self):
        return tuple(MappingProxyType(dict(self._match_reviews[key]))
                     for key in sorted(self._match_reviews))

    @property
    def statement_checks(self):
        return tuple(MappingProxyType(dict(self._statement_checks[key]))
                     for key in sorted(self._statement_checks))

    def review_row(self, source_hash: str, row_hash: str,
                   action: ImportDecision, actor: str, *, permissions=None, company_id=None) -> RowDecision:
        if permissions is not None:
            permissions.authorize("review_import", company_id=company_id)
        if not isinstance(action, ImportDecision):
            raise ValueError("An explicit import decision is required.")
        if not isinstance(actor, str) or not actor.strip():
            raise ValueError("A nonempty review actor is required.")
        batch = next((batch for batch in self._batches
                      if batch.source.content_hash == source_hash), None)
        if batch is None or not any(row.row_hash == row_hash for row in batch.rows):
            raise ValueError("The requested import row was not found.")
        if any(decision.source_hash == source_hash and decision.row_hash == row_hash
               for decision in self._decisions):
            raise ValueError("The requested import row already has a review decision.")
        decision = RowDecision(source_hash, row_hash, action, actor.strip())
        if self._batch_store is not None:
            self._batch_store.save_decision(decision)
        self._decisions.append(decision)
        return decision

    def review_summary(self, source_hash, *, permissions=None, company_id=None):
        if permissions is not None:
            permissions.authorize("review_import", company_id=company_id)
        batch = next((batch for batch in self._batches
                      if batch.source.content_hash == source_hash), None)
        if batch is None:
            raise ValueError("The requested import batch was not found.")
        decisions = [decision for decision in self._decisions
                     if decision.source_hash == source_hash]
        accepted = sum(decision.action == ImportDecision.ACCEPT for decision in decisions)
        rejected = sum(decision.action == ImportDecision.REJECT for decision in decisions)
        pending = len(batch.rows) - len(decisions)
        return MappingProxyType({"source_hash": source_hash, "status": batch.status,
                                 "total_rows": len(batch.rows), "accepted": accepted,
                                 "rejected": rejected, "pending": pending,
                                 "complete": pending == 0})

    def approved_rows(self, source_hash, *, permissions=None, company_id=None):
        if permissions is not None:
            permissions.authorize("review_import", company_id=company_id)
        batch = next((item for item in self._batches if item.source.content_hash == source_hash), None)
        if batch is None:
            raise ValueError("The requested import batch was not found.")
        if batch.status is not ImportStatus.REVIEW:
            raise ValueError("Only a reviewable import batch can be approved.")
        if source_hash in self._reversed_sources:
            raise ValueError("The requested import batch was reversed.")
        decisions = {decision.row_hash: decision for decision in self._decisions
                     if decision.source_hash == source_hash}
        if len(decisions) != len(batch.rows):
            raise ValueError("Every import row must be reviewed before approval export.")
        return tuple(row for row in batch.rows
                     if decisions[row.row_hash].action == ImportDecision.ACCEPT)

    @property
    def posting_receipts(self):
        return tuple(MappingProxyType({"source_hash": source_hash, "row_hash": row_hash,
                                       "receipt": receipt})
                     for (source_hash, row_hash), receipt in sorted(self._posting_receipts.items()))

    @property
    def reversal_receipts(self):
        return tuple(MappingProxyType({"source_hash": source_hash, "reversal_id": reversal_id,
                                       "row_hash": row_hash, "receipt": receipt})
                     for (source_hash, reversal_id, row_hash), receipt
                     in sorted(self._reversal_posting_receipts.items()))

    @staticmethod
    def _import_posting_command_id(source_hash, row_hash, company_id):
        return str(uuid5(NAMESPACE_URL,
                         f"aera-import-posting:{source_hash}:{row_hash}:{company_id}"))

    def post_approved(self, source_hash, company_service, company_path, *, command_builder,
                      actor, encryption_password=None, permissions=None, company_id=None):
        """Post fully reviewed rows through the ordinary company journal boundary.

        Rows are posted individually. If a later row fails, successful earlier
        receipts are retained and can be retried idempotently with the same IDs.
        """
        if not callable(command_builder):
            raise ValueError("An import-to-journal command builder is required.")
        if not isinstance(actor, str) or not actor.strip():
            raise ValueError("A journal posting actor is required.")
        if permissions is not None:
            if not isinstance(company_id, str) or not company_id.strip():
                raise ValueError("Company scope is required for permissioned import posting.")
            permissions.authorize("review_import", company_id=company_id)
        rows = self.approved_rows(source_hash, permissions=permissions, company_id=company_id)
        inspect = getattr(company_service, "inspect", None)
        validate = getattr(company_service, "validate", None)
        post = getattr(company_service, "post", None)
        if not all(callable(method) for method in (inspect, validate, post)):
            raise ValueError("A company service with inspect, validate, and post is required.")
        snapshot, _native = inspect(company_path, encryption_password=encryption_password,
                                    permissions=permissions)
        ledger_company_id = snapshot.metadata.get("company_id")
        if not isinstance(ledger_company_id, str) or not ledger_company_id.strip():
            raise ValueError("Company service returned no company identity.")
        if company_id is not None and company_id.strip() != ledger_company_id:
            raise ValueError("Permission company scope does not match the posting company.")
        prepared = []
        seen_commands = set()
        for row in rows:
            command_id = self._import_posting_command_id(source_hash, row.row_hash, ledger_company_id)
            command = command_builder(row, command_id)
            if (not isinstance(command, PostingCommand) or command.command_id != command_id or
                    command.company_id != ledger_company_id):
                raise ValueError("Import builder must return a source-stable command for this company.")
            prior_command = self._posting_commands.get((source_hash, row.row_hash))
            if prior_command is not None and prior_command != command:
                raise ValueError("A retried import row changed its previously validated journal command.")
            if command_id in seen_commands:
                raise ValueError("Import rows must map to unique journal command IDs.")
            seen_commands.add(command_id)
            validate(company_path, command, encryption_password=encryption_password,
                     permissions=permissions)
            prepared.append((row, command))
        receipts = []
        for row, command in prepared:
            current, _native = inspect(company_path, encryption_password=encryption_password,
                                       permissions=permissions)
            if current.metadata.get("company_id") != ledger_company_id:
                raise ValueError("Company identity changed during import posting.")
            receipt = post(company_path, command, expected_generation=current.generation,
                           actor=actor.strip(), approved=True,
                           encryption_password=encryption_password, permissions=permissions)
            if (not isinstance(receipt, Receipt) or receipt.command_id != command.command_id or
                    type(receipt.generation) is not int or receipt.generation < 1 or
                    not re.fullmatch(r"[0-9a-f]{64}", receipt.payload_hash)):
                raise ValueError("Company service returned no matching native posting receipt.")
            try:
                if UUID(receipt.native_transaction_id).int == 0:
                    raise ValueError
            except (ValueError, TypeError, AttributeError) as error:
                raise ValueError("Native posting receipt has an invalid transaction identity.") from error
            if self._batch_store is not None and (source_hash, row.row_hash) not in self._posting_receipts:
                self._batch_store.save_posting(source_hash, row.row_hash, command, receipt)
            self._posting_receipts[(source_hash, row.row_hash)] = receipt
            self._posting_commands[(source_hash, row.row_hash)] = command
            receipts.append(receipt)
        return tuple(receipts)

    def reverse_posted_batch(self, source_hash, reversal_id, company_service, company_path, *,
                             reversal_date, actor, encryption_password=None,
                             permissions=None, company_id=None):
        """Reverse every posted row through balanced, native journal commands."""
        if not isinstance(reversal_id, str) or not reversal_id.strip():
            raise ValueError("A reversal ID is required.")
        reversal_key = reversal_id.strip()
        if type(reversal_date) is not date or not isinstance(actor, str) or not actor.strip():
            raise ValueError("A calendar reversal date and posting actor are required.")
        if permissions is not None:
            if not isinstance(company_id, str) or not company_id.strip():
                raise ValueError("Company scope is required for permissioned import reversal.")
            permissions.authorize("review_import", company_id=company_id)
        batch = next((item for item in self._batches
                      if item.source.content_hash == source_hash), None)
        if batch is None or batch.status is not ImportStatus.REVIEW:
            raise ValueError("A reviewable import batch is required for reversal.")
        decisions = {decision.row_hash: decision for decision in self._decisions
                     if decision.source_hash == source_hash}
        if len(decisions) != len(batch.rows):
            raise ValueError("Every import row must be reviewed before reversal.")
        rows = tuple(row for row in batch.rows
                     if decisions[row.row_hash].action is ImportDecision.ACCEPT)
        if not rows:
            raise ValueError("The import batch contains no accepted rows to reverse.")
        existing = next((item for item in self._reversals
                         if item["source_hash"] == source_hash), None)
        if existing is not None:
            if existing.get("reversal_id") != reversal_key:
                raise ValueError("The import batch already has a different reversal.")
            if self._reversal_row_hashes.get((source_hash, reversal_key)) != tuple(row.row_hash for row in rows):
                raise ValueError("The accepted rows changed after the reversal started.")
            receipt_keys = [(source_hash, reversal_key, row.row_hash) for row in rows]
            if all(key in self._reversal_posting_receipts for key in receipt_keys):
                return tuple(self._reversal_posting_receipts[key] for key in receipt_keys)
        if source_hash in self._reversed_sources:
            raise ValueError("The import batch was already reversed outside the ledger workflow.")
        if any(item.get("reversal_id") == reversal_key and item.get("source_hash") != source_hash
               for item in self._reversals):
            raise ValueError("Reversal ID was already used by another import batch.")
        active_partial_reversals = {
            item["reversal_id"] for item in self._reversals
            if item["source_hash"] == source_hash and item["reversal_id"] != reversal_key
            and not item.get("completed", False)
        }
        if active_partial_reversals:
            raise ValueError("Resume the in-progress reversal before starting another reversal.")
        originals = []
        for row in rows:
            key = (source_hash, row.row_hash)
            original_command = self._posting_commands.get(key)
            original_receipt = self._posting_receipts.get(key)
            if original_command is None or original_receipt is None:
                raise ValueError("Every accepted import row must be posted before its batch can be reversed.")
            originals.append((row, original_command, original_receipt))

        inspect = getattr(company_service, "inspect", None)
        validate = getattr(company_service, "validate", None)
        post = getattr(company_service, "post", None)
        if not all(callable(method) for method in (inspect, validate, post)):
            raise ValueError("A company service with inspect, validate, and post is required.")
        snapshot, _native = inspect(company_path, encryption_password=encryption_password,
                                    permissions=permissions)
        ledger_company_id = snapshot.metadata.get("company_id")
        if not isinstance(ledger_company_id, str) or not ledger_company_id.strip():
            raise ValueError("Company service returned no company identity.")
        if company_id is not None and company_id.strip() != ledger_company_id:
            raise ValueError("Permission company scope does not match the posting company.")
        prepared = []
        row_set_key = (source_hash, reversal_key)
        current_row_hashes = tuple(row.row_hash for row in rows)
        prior_row_hashes = self._reversal_row_hashes.get(row_set_key)
        if prior_row_hashes is not None and prior_row_hashes != current_row_hashes:
            raise ValueError("The accepted rows changed during an incomplete reversal retry.")
        self._reversal_row_hashes[row_set_key] = current_row_hashes
        for row, original, original_receipt in originals:
            if original.company_id != ledger_company_id:
                raise ValueError("Original import posting belongs to a different company.")
            identity = f"aera-import-reversal:{source_hash}:{reversal_key}:{row.row_hash}:{ledger_company_id}"
            command_id = str(uuid5(NAMESPACE_URL, identity))
            splits = tuple(SplitInput(split.account_id, format(-Decimal(split.value), "f"),
                                      f"Reversal {reversal_key} of {original.command_id}; "
                                      f"row {row.row_hash}; {split.memo}"[:2000])
                           for split in original.splits)
            command = PostingCommand(command_id, ledger_company_id, reversal_date.isoformat(),
                                     original.currency, f"Import reversal {reversal_key}", splits)
            validate(company_path, command, encryption_password=encryption_password,
                     permissions=permissions)
            prepared.append((row, command))
        reversal_record = {"source_hash": source_hash, "reversal_id": reversal_key,
                           "actor": actor.strip(),
                           "sequence": existing["sequence"] if existing is not None else len(self._reversals) + 1,
                           "reversal_date": reversal_date.isoformat(),
                           "row_hashes": current_row_hashes, "completed": False}
        if self._batch_store is not None:
            self._batch_store.save_reversal(reversal_record)
        if existing is None:
            self._reversals.append(dict(reversal_record))
        receipts = []
        for row, command in prepared:
            current, _native = inspect(company_path, encryption_password=encryption_password,
                                       permissions=permissions)
            if current.metadata.get("company_id") != ledger_company_id:
                raise ValueError("Company identity changed during import reversal.")
            receipt = post(company_path, command, expected_generation=current.generation,
                           actor=actor.strip(), approved=True,
                           encryption_password=encryption_password, permissions=permissions)
            if (not isinstance(receipt, Receipt) or receipt.command_id != command.command_id or
                    type(receipt.generation) is not int or receipt.generation < 1 or
                    not re.fullmatch(r"[0-9a-f]{64}", receipt.payload_hash)):
                raise ValueError("Company service returned no matching native reversal receipt.")
            try:
                if UUID(receipt.native_transaction_id).int == 0:
                    raise ValueError
            except (ValueError, TypeError, AttributeError) as error:
                raise ValueError("Native reversal receipt has an invalid transaction identity.") from error
            receipt_key = (source_hash, reversal_key, row.row_hash)
            if self._batch_store is not None and receipt_key not in self._reversal_posting_receipts:
                self._batch_store.save_reversal_receipt(source_hash, reversal_key, row.row_hash, receipt)
            self._reversal_posting_receipts[receipt_key] = receipt
            receipts.append(receipt)
        if self._batch_store is not None:
            self._batch_store.complete_reversal(source_hash, reversal_key)
        completed = next((item for item in self._reversals
                          if item["source_hash"] == source_hash), None)
        if completed is not None:
            completed["completed"] = True
        self._reversed_sources.add(source_hash)
        return tuple(receipts)

    def approved_export(self, source_hash, *, permissions=None, company_id=None):
        """Return a deterministic, provenance-preserving posting handoff."""
        if permissions is not None:
            permissions.authorize("review_import", company_id=company_id)
        batch = next((item for item in self._batches
                      if item.source.content_hash == source_hash), None)
        if batch is None:
            raise ValueError("The requested import batch was not found.")
        if batch.status is not ImportStatus.REVIEW:
            raise ValueError("Only a reviewable import batch can be approved.")
        if source_hash in self._reversed_sources:
            raise ValueError("The requested import batch was reversed.")
        decisions = {decision.row_hash: decision for decision in self._decisions
                     if decision.source_hash == source_hash}
        if len(decisions) != len(batch.rows):
            raise ValueError("Every import row must be reviewed before approval export.")
        rows = []
        for row in batch.rows:
            decision = decisions[row.row_hash]
            if decision.action is not ImportDecision.ACCEPT:
                continue
            rows.append(MappingProxyType({
                "row_number": row.row_number,
                "values": MappingProxyType(dict(row.values)),
                "row_hash": row.row_hash,
                "reviewer": decision.actor,
            }))
        return MappingProxyType({
            "source": batch.source.identity,
            "original_source_hash": batch.original_source_hash or batch.source.content_hash,
            "rows": tuple(rows),
        })

    def recognize_format(self, source_name, content):
        return self.recognize_format_details(source_name, content)["format"]

    def recognize_format_details(self, source_name, content):
        """Return deterministic format recognition evidence for review UIs."""
        if not isinstance(source_name, str) or not source_name.strip() or not isinstance(content, bytes):
            raise ValueError("A source name and byte content are required.")
        suffix = source_name.lower().rsplit(".", 1)[-1] if "." in source_name else ""
        supported = {"csv", "xlsx", "qif", "ofx", "qfx", "qbo", "iif", "pdf", "clipboard"}

        def result(format_name, confidence, score, reason, **details):
            return {"format": format_name, "confidence": confidence, "score": score,
                    "reason": reason, "review_required": score < 0.9, **details}

        if content.startswith(b"%PDF-"):
            return result("pdf", "signature", 0.99, "pdf_signature")
        try:
            with ZipFile(BytesIO(content)) as archive:
                names = set(archive.namelist())
                if {"[Content_Types].xml", "xl/workbook.xml", "xl/worksheets/sheet1.xml"} <= names:
                    return result("xlsx", "signature", 0.99, "xlsx_package_signature")
        except (BadZipFile, OSError):
            pass
        normalized = content.lstrip(b"\xef\xbb\xbf \t\r\n").upper()
        if normalized.startswith(b"<OFX") or normalized.startswith(b"OFXHEADER:"):
            if suffix in {"qbo", "qfx"}:
                return result(suffix, "signature", 0.99, "ofx_signature_extension_variant")
            return result("ofx", "signature", 0.99, "ofx_signature")
        signature_content = content.lstrip(b"\xef\xbb\xbf \t\r\n")
        if re.match(rb"(?im)^!TYPE\s*:\s*(BANK|CASH|CCARD|INVESTMENT)\b", signature_content):
            return result("qif", "signature", 0.98, "qif_type_header")
        first_line = next((line for line in signature_content.splitlines() if line.strip()), b"")
        if first_line.upper().startswith(b"!TRNS\t"):
            return result("iif", "signature", 0.98, "iif_transaction_header")
        if suffix in {"clipboard", "tsv"}:
            return result("clipboard", "extension", 0.75, "tabular_extension_unverified")
        try:
            sample = content[:65536].decode("utf-8-sig")
            sniffed = csv.Sniffer().sniff(sample, delimiters=",;\t")
            rows = []
            for row in csv.reader(io.StringIO(sample), sniffed, strict=True):
                if row and any(value.strip() for value in row):
                    rows.append(row)
                if len(rows) >= 12:
                    break
            if len(rows) >= 2 and len(rows[0]) > 1 and all(
                    len(row) == len(rows[0]) for row in rows[1:]):
                tabular_format = "clipboard" if sniffed.delimiter == "\t" else "csv"
                if suffix == tabular_format:
                    return result(tabular_format, "content", 0.99, "extension_content_match",
                                  **({"delimiter": sniffed.delimiter} if tabular_format == "csv" else {}))
                if suffix in {"", "data", "txt", "bin"}:
                    return result(tabular_format, "content", 0.84, "structured_delimited_text",
                                  **({"delimiter": sniffed.delimiter} if tabular_format == "csv" else {}))
                return result(tabular_format, "content", 0.82, "content_extension_mismatch",
                              **({"delimiter": sniffed.delimiter} if tabular_format == "csv" else {}))
        except (UnicodeDecodeError, csv.Error):
            pass
        if suffix in supported:
            return result(suffix, "extension", 0.65, "filename_extension_unverified")
        raise ValueError("Import format could not be recognized from its contents or filename.")

    def import_content(self, source_name, content):
        """Recognize and route a file import into the review-only inbox."""
        recognition = self.recognize_format_details(source_name, content)
        format_name = recognition["format"]
        if format_name == "clipboard":
            text = content.decode("utf-8-sig")
            batch = self.import_clipboard(source_name, text)
            return self._replace_last_batch(replace(batch, recognition=recognition))
        if format_name in {"xlsx", "pdf"}:
            batch = getattr(self, f"import_{format_name}")(source_name, content)
            return self._replace_last_batch(replace(batch, recognition=recognition))
        try:
            text = content.decode("utf-8-sig")
        except (AttributeError, UnicodeDecodeError) as error:
            raise ValueError("Text import content must be valid UTF-8 bytes.") from error
        importer = getattr(self, f"import_{format_name}", None)
        if importer is None:
            raise ValueError(f"Import format {format_name} is not supported.")
        if format_name == "csv":
            batch = importer(source_name, text, delimiter=recognition.get("delimiter", ","))
        else:
            batch = importer(source_name, text)
        return self._replace_last_batch(replace(batch, recognition=recognition))

    def save_mapping(self, name, mapping):
        if not isinstance(name, str) or not name.strip() or not isinstance(mapping, dict) or not mapping:
            raise ValueError("A mapping name and nonempty mapping are required.")
        if any(not isinstance(target, str) or not target.strip() or
               not isinstance(source, str) or not source.strip()
               for target, source in mapping.items()):
            raise ValueError("Mapping fields must be nonempty strings.")
        normalized = {}
        for target, source in mapping.items():
            target_key = target.strip()
            if target_key in normalized:
                raise ValueError("Mapping targets collide after normalization.")
            normalized[target_key] = source.strip()
        key = name.strip()
        if key in self._mappings:
            raise ValueError("Mapping name already exists.")
        if self._mapping_store is not None:
            self._mapping_store.save(key, normalized)
        self._mappings[key] = normalized
        return dict(self._mappings[key])

    def apply_mapping(self, source_hash, mapping_name):
        batch = next((item for item in self._batches if item.source.content_hash == source_hash), None)
        mapping_key = mapping_name.strip() if isinstance(mapping_name, str) else mapping_name
        mapping = self._mappings.get(mapping_key)
        if batch is None or mapping is None:
            raise ValueError("Import batch or mapping was not found.")
        if batch.status is not ImportStatus.REVIEW:
            raise ValueError("Only a reviewable import batch can be mapped.")
        if source_hash in self._reversed_sources:
            raise ValueError("The requested import batch was reversed.")
        rows = []
        for row in batch.rows:
            values = {target: row.values.get(source, "") for target, source in mapping.items()}
            if any(value == "" for value in values.values()):
                raise ValueError("Import row is missing a mapped source field.")
            rows.append(ImportRow(row.row_number, MappingProxyType(values),
                                  _row_hash(row.row_number, values)))
        mapped_rows = tuple(rows)
        mapped_hash = content_hash({
            "source_content_hash": batch.source.content_hash,
            "mapping_name": mapping_key,
            "rows": [dict(row.values) for row in mapped_rows],
        })
        existing = next((item for item in self._batches
                         if item.source.content_hash == mapped_hash), None)
        if existing is not None:
            return existing
        mapped_source = replace(
            batch.source,
            source_id=f"{batch.source.source_id}:mapping:{mapping_key}",
            content_hash=mapped_hash,
        )
        mapped_batch = ImportBatch(
            mapped_source, mapped_rows, ImportStatus.REVIEW,
            batch.original_source_hash or batch.source.content_hash)
        return self._append_batch(mapped_batch)

    def check_statement_completeness(self, source_hash, *, beginning_balance, ending_balance,
                                     statement_source_hash=None, account_id=None,
                                     period_start=None, period_end=None):
        """Compare activity to balances, optionally retaining source-linked statement evidence."""
        batch = next((item for item in self._batches if item.source.content_hash == source_hash), None)
        if batch is None or batch.status is not ImportStatus.REVIEW or not batch.rows:
            raise ValueError("A nonempty reviewable import batch is required.")
        metadata = (statement_source_hash, account_id, period_start, period_end)
        if any(value is not None for value in metadata):
            if (not all(value is not None for value in metadata) or
                    not isinstance(account_id, str) or not account_id.strip() or
                    type(period_start) is not date or type(period_end) is not date or
                    period_end < period_start):
                raise ValueError("Statement source, account, and valid period boundaries are required together.")
            statement_batch = next((item for item in self._batches
                                    if item.source.content_hash == statement_source_hash), None)
            if (statement_batch is None or statement_batch.status is not ImportStatus.REVIEW or
                    statement_source_hash == source_hash):
                raise ValueError("A separate reviewable statement source must be imported first.")
            activity_rows = []
            for row in batch.rows:
                raw_date = row.values.get("date")
                if not isinstance(raw_date, str):
                    raise ValueError("Map every activity row to an ISO date before period reconciliation.")
                try:
                    row_date = date.fromisoformat(raw_date.strip())
                except ValueError as error:
                    raise ValueError("Activity row date is invalid for statement reconciliation.") from error
                if period_start <= row_date <= period_end:
                    activity_rows.append(row)
        else:
            activity_rows = list(batch.rows)
        if not isinstance(beginning_balance, str) or not isinstance(ending_balance, str):
            raise ValueError("Statement balances must be exact decimal strings.")
        try:
            beginning = Decimal(beginning_balance)
            ending = Decimal(ending_balance)
        except InvalidOperation as error:
            raise ValueError("Statement balances must be exact decimal strings.") from error
        if not beginning.is_finite() or not ending.is_finite():
            raise ValueError("Statement balances must be finite.")
        imported = Decimal("0")
        for row in activity_rows:
            amount = row.values.get("amount")
            if not isinstance(amount, str):
                raise ValueError("Map every imported row to an exact amount before checking completeness.")
            try:
                value = Decimal(amount)
            except InvalidOperation as error:
                raise ValueError("Imported amount is invalid.") from error
            if not value.is_finite():
                raise ValueError("Imported amount must be finite.")
            imported += value
        expected = ending - beginning
        difference = imported - expected
        result = {
            "source_hash": batch.source.content_hash,
            "original_source_hash": batch.original_source_hash or batch.source.content_hash,
            "beginning_balance": format(beginning, "f"),
            "ending_balance": format(ending, "f"),
            "expected_change": format(expected, "f"),
            "imported_change": format(imported, "f"),
            "difference": format(difference, "f"),
            "status": "tied" if difference == 0 else "discrepancy",
            "row_hashes": tuple(row.row_hash for row in activity_rows),
        }
        if statement_source_hash is not None:
            result.update({"statement_source_hash": statement_source_hash,
                           "account_id": account_id.strip(),
                           "period_start": period_start.isoformat(),
                           "period_end": period_end.isoformat()})
            result["check_id"] = content_hash({
                "source_hash": source_hash, "statement_source_hash": statement_source_hash,
                "account_id": account_id.strip(), "period_start": period_start.isoformat(),
                "period_end": period_end.isoformat()})
            if self._batch_store is not None:
                self._batch_store.save_statement_check(result)
            self._statement_checks[result["check_id"]] = result
        return MappingProxyType(result)

    def match_candidates(self, source_hash, records):
        """Expose exact ledger candidates for each mapped import row without selecting one."""
        batch = next((item for item in self._batches if item.source.content_hash == source_hash), None)
        if batch is None or batch.status is not ImportStatus.REVIEW or not batch.rows:
            raise ValueError("A nonempty reviewable import batch is required.")
        if not isinstance(records, (tuple, list)):
            raise ValueError("Existing ledger records must be a sequence.")
        results = []
        for row in batch.rows:
            imported = row.values
            if not isinstance(imported.get("date"), str) or not isinstance(imported.get("amount"), str):
                raise ValueError("Map every imported row to date and amount before matching.")
            try:
                result = review_import_match({"date": imported["date"],
                                              "amount": imported["amount"]}, records)
            except MatchError as error:
                raise ValueError("Imported row or existing transaction data is invalid for matching.") from error
            results.append(MappingProxyType({
                "row_number": row.row_number,
                "row_hash": row.row_hash,
                "status": result["status"],
                "confidence": result["confidence"],
                "candidate_ids": result["candidates"],
            }))
        return tuple(results)

    def review_match(self, source_hash, row_hash, records, actor, *, review_id, selected_id=None,
                     permissions=None, company_id=None):
        """Record a human ledger-match decision tied to an imported row."""
        if permissions is not None:
            permissions.authorize("review_import", company_id=company_id)
        batch = next((item for item in self._batches if item.source.content_hash == source_hash), None)
        row = next((item for item in batch.rows if item.row_hash == row_hash), None) if batch else None
        if batch is None or batch.status is not ImportStatus.REVIEW or row is None:
            raise ValueError("A reviewable import row is required for match review.")
        values = row.values
        if not isinstance(values.get("date"), str) or not isinstance(values.get("amount"), str):
            raise ValueError("Map the imported row to date and amount before match review.")
        if not isinstance(review_id, str) or not review_id.strip():
            raise ValueError("A match review ID is required.")
        if not isinstance(actor, str) or not actor.strip():
            raise ValueError("A match reviewer is required.")
        try:
            result = review_import_match({"date": values["date"], "amount": values["amount"]}, records)
        except MatchError as error:
            raise ValueError("Imported row or existing transaction data is invalid for matching.") from error
        if result["status"] == "manual_review" and selected_id is None:
            raise ValueError("Possible or ambiguous matches require an explicit candidate selection.")
        if selected_id is not None:
            selected_id = selected_id.strip() if isinstance(selected_id, str) else selected_id
            if selected_id not in result["candidates"]:
                raise ValueError("Selected match is not a candidate.")
        key = review_id.strip()
        record = {"review_id": key, "source_hash": source_hash, "original_source_hash":
                  batch.original_source_hash or source_hash, "row_hash": row.row_hash,
                  "row_number": row.row_number, "actor": actor.strip(), "status": result["status"],
                  "confidence": result["confidence"], "candidate_ids": result["candidates"],
                  "selected_id": selected_id}
        prior = self._match_reviews.get(key)
        if prior is not None and prior != record:
            raise ValueError("Match review ID was already recorded with different content.")
        if selected_id is not None:
            owner = self._selected_match_ids.get(selected_id)
            if owner is not None and owner != key:
                raise ValueError("Candidate is already selected by another match review.")
        if prior is None and self._batch_store is not None:
            self._batch_store.save_match_review(record)
        if selected_id is not None:
            self._selected_match_ids[selected_id] = key
        self._match_reviews[key] = record
        return MappingProxyType(dict(record))

    def reverse_batch(self, source_hash, actor, *, permissions=None, company_id=None):
        if permissions is not None:
            permissions.authorize("review_import", company_id=company_id)
        if not isinstance(actor, str) or not actor.strip():
            raise ValueError("A reversal actor is required.")
        if not any(batch.source.content_hash == source_hash for batch in self._batches):
            raise ValueError("The requested import batch was not found.")
        if source_hash in self._reversed_sources:
            raise ValueError("The requested import batch was already reversed.")
        if any(item.get("source_hash") == source_hash and item.get("completed") is False
               for item in self._reversals):
            raise ValueError("Resume the in-progress ledger reversal before recording a batch reversal.")
        if any(key[0] == source_hash for key in self._reversal_posting_receipts):
            raise ValueError("A ledger reversal is in progress; resume it through the posting service.")
        reversal = {"source_hash": source_hash, "actor": actor.strip(),
                    "sequence": len(self._reversals) + 1}
        self._reversals.append(reversal)
        self._reversed_sources.add(source_hash)
        return dict(reversal)

    @property
    def reversals(self):
        return tuple(MappingProxyType(dict(reversal)) for reversal in self._reversals)

    def import_csv(self, source_name: str, text: str, *, delimiter=",") -> ImportBatch:
        if not isinstance(source_name, str) or not source_name.strip():
            raise ValueError("A source name is required.")
        if not isinstance(text, str) or not text:
            raise ValueError("CSV content is required.")
        if not isinstance(delimiter, str) or len(delimiter) != 1 or delimiter in "\r\n\"":
            raise ValueError("CSV delimiter must be one valid character.")
        source_digest = content_hash(text)
        source = SourceRecord(source_name.strip(), "csv", source_digest,
                              datetime.now(timezone.utc), Availability.AVAILABLE)
        status = self._existing_source_status(source)
        if status is not None:
            batch = ImportBatch(source, (), status)
            return self._append_batch(batch)
        reader = csv.DictReader(io.StringIO(text, newline=""), delimiter=delimiter)
        if not reader.fieldnames or any(not field for field in reader.fieldnames):
            raise ValueError("CSV must contain a nonempty header row.")
        rows = []
        for number, row in enumerate(reader, start=2):
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f"CSV row {number} has the wrong number of fields.")
            values = MappingProxyType(dict(row))
            rows.append(ImportRow(number, values, _row_hash(number, values)))
        batch = ImportBatch(source, tuple(rows), ImportStatus.REVIEW)
        return self._append_batch(batch)

    def import_clipboard(self, source_name: str, text: str) -> ImportBatch:
        """Parse tabular clipboard text as CSV while retaining clipboard provenance."""
        batch = self.import_csv(source_name, text)
        source = replace(batch.source, source_type="clipboard")
        clipboard_batch = replace(batch, source=source)
        self._replace_last_batch(clipboard_batch)
        return clipboard_batch

    def import_qif(self, source_name: str, text: str) -> ImportBatch:
        if not isinstance(source_name, str) or not source_name.strip() or not isinstance(text, str) or not text:
            raise ValueError("A QIF source name and content are required.")
        source_digest = content_hash(text)
        source = SourceRecord(source_name.strip(), "qif", source_digest,
                              datetime.now(timezone.utc), Availability.AVAILABLE)
        status = self._existing_source_status(source)
        if status is not None:
            batch = ImportBatch(source, (), status)
            return self._append_batch(batch)
        rows = []
        current = {}
        start_line = 0
        for number, raw in enumerate(text.splitlines(), start=1):
            line = raw.strip()
            if not line or line.startswith("!"):
                continue
            if line == "^":
                if "date" not in current or "amount" not in current:
                    raise ValueError(f"QIF transaction at line {start_line} is incomplete.")
                values = MappingProxyType(dict(current))
                rows.append(ImportRow(start_line, values, _row_hash(start_line, values)))
                current, start_line = {}, 0
                continue
            if len(line) < 2 or line[0] not in "DTPML":
                raise ValueError(f"Unsupported QIF field at line {number}.")
            if not start_line:
                start_line = number
            field = {"D": "date", "T": "amount", "P": "payee",
                     "M": "memo", "L": "category"}[line[0]]
            current[field] = line[1:]
        if current:
            raise ValueError("QIF transaction is missing its terminator.")
        batch = ImportBatch(source, tuple(rows), ImportStatus.REVIEW)
        return self._append_batch(batch)

    def import_ofx(self, source_name: str, text: str) -> ImportBatch:
        if not isinstance(source_name, str) or not source_name.strip() or not isinstance(text, str) or not text:
            raise ValueError("An OFX source name and content are required.")
        source_digest = content_hash(text)
        source = SourceRecord(source_name.strip(), "ofx", source_digest,
                              datetime.now(timezone.utc), Availability.AVAILABLE)
        status = self._existing_source_status(source)
        if status is not None:
            batch = ImportBatch(source, (), status)
            return self._append_batch(batch)
        rows = []

        def add_transaction(fields, number):
            if not fields.get("fitid") or not fields.get("dtposted") or not fields.get("trnamt"):
                raise ValueError("OFX transaction requires FITID, DTPOSTED, and TRNAMT.")
            fields["date"] = fields["dtposted"][:8]
            fields["amount"] = fields["trnamt"]
            values = MappingProxyType(fields)
            rows.append(ImportRow(number, values, _row_hash(number, values)))

        try:
            root = ET.fromstring(text)
        except ET.ParseError:
            transactions = re.finditer(r"(?is)<STMTTRN\b[^>]*>(.*?)</STMTTRN\s*>", text)
            for number, transaction in enumerate(transactions, start=1):
                fields = {name.lower(): unescape(value.strip())
                          for name, value in re.findall(
                              r"(?im)<([A-Z][A-Z0-9]*)\s*>\s*([^<\r\n]*)", transaction.group(1))}
                add_transaction(fields, number)
        else:
            for number, transaction in enumerate(root.iter(), start=1):
                if transaction.tag.upper().split("}")[-1] != "STMTTRN":
                    continue
                fields = {}
                for child in transaction:
                    fields[child.tag.upper().split("}")[-1].lower()] = (child.text or "").strip()
                add_transaction(fields, number)
        if not rows:
            raise ValueError("OFX contains no bank transactions.")
        batch = ImportBatch(source, tuple(rows), ImportStatus.REVIEW)
        return self._append_batch(batch)

    def import_iif(self, source_name: str, text: str) -> ImportBatch:
        if not isinstance(source_name, str) or not source_name.strip() or not isinstance(text, str) or not text:
            raise ValueError("An IIF source name and content are required.")
        source_digest = content_hash(text)
        source = SourceRecord(source_name.strip(), "iif", source_digest,
                              datetime.now(timezone.utc), Availability.AVAILABLE)
        status = self._existing_source_status(source)
        if status is not None:
            batch = ImportBatch(source, (), status)
            return self._append_batch(batch)
        lines = list(csv.reader(io.StringIO(text, newline=""), delimiter="\t"))
        rows = []
        headers = None
        for number, fields in enumerate(lines, start=1):
            if not fields or fields[0] != "!TRNS":
                continue
            headers = [field.strip().lower() for field in fields[1:]]
            break
        if not headers or any(not header for header in headers):
            raise ValueError("IIF requires a !TRNS header.")
        for number, fields in enumerate(lines, start=1):
            if not fields or fields[0] != "TRNS":
                continue
            values = fields[1:]
            if len(values) != len(headers):
                raise ValueError(f"IIF transaction at line {number} has the wrong number of fields.")
            row = dict(zip(headers, values))
            if not row.get("date") or not row.get("amount"):
                raise ValueError(f"IIF transaction at line {number} requires date and amount.")
            mapped = {"date": row["date"], "amount": row["amount"], **row}
            frozen = MappingProxyType(mapped)
            rows.append(ImportRow(number, frozen, _row_hash(number, frozen)))
        if not rows:
            raise ValueError("IIF contains no transactions.")
        batch = ImportBatch(source, tuple(rows), ImportStatus.REVIEW)
        return self._append_batch(batch)

    def import_qbo(self, source_name: str, text: str) -> ImportBatch:
        batch = self.import_ofx(source_name, text)
        qbo_source = replace(batch.source, source_type="qbo")
        qbo_batch = replace(batch, source=qbo_source)
        self._replace_last_batch(qbo_batch)
        return qbo_batch

    def import_qfx(self, source_name: str, text: str) -> ImportBatch:
        batch = self.import_ofx(source_name, text)
        qfx_source = replace(batch.source, source_type="qfx")
        qfx_batch = replace(batch, source=qfx_source)
        self._replace_last_batch(qfx_batch)
        return qfx_batch

    def import_xlsx(self, source_name: str, content: bytes) -> ImportBatch:
        if not isinstance(source_name, str) or not source_name.strip() or not isinstance(content, bytes) or not content:
            raise ValueError("An XLSX source name and content are required.")
        source_digest = content_hash(content.hex())
        source = SourceRecord(source_name.strip(), "xlsx", source_digest,
                              datetime.now(timezone.utc), Availability.AVAILABLE)
        status = self._existing_source_status(source)
        if status is not None:
            batch = ImportBatch(source, (), status)
            return self._append_batch(batch)
        try:
            with ZipFile(BytesIO(content)) as archive:
                sheet = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
                try:
                    shared_root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
                    shared_strings = ["".join(
                        node.text or "" for node in item.iter()
                        if node.tag.split("}")[-1] == "t")
                        for item in shared_root
                        if item.tag.split("}")[-1] == "si"]
                except KeyError:
                    shared_strings = []
        except (BadZipFile, KeyError, ET.ParseError) as error:
            raise ValueError("XLSX first worksheet is malformed or missing.") from error
        rows = []
        for row_number, row in enumerate((node for node in sheet.iter() if node.tag.split("}")[-1] == "row"), start=1):
            cells = {}
            next_column = 0
            for cell in row:
                if cell.tag.split("}")[-1] != "c":
                    continue
                reference = cell.attrib.get("r", "")
                letters = "".join(character for character in reference if character.isalpha())
                if letters:
                    column = 0
                    for character in letters.upper():
                        column = column * 26 + ord(character) - ord("A") + 1
                    column -= 1
                else:
                    column = next_column
                if column < 0 or column >= 16384:
                    raise ValueError("XLSX cell column is outside worksheet limits.")
                inline = next((node for node in cell.iter() if node.tag.split("}")[-1] == "t"), None)
                raw = next((node.text for node in cell if node.tag.split("}")[-1] == "v"), "")
                if cell.attrib.get("t") == "s":
                    try:
                        value = shared_strings[int(raw)]
                    except (ValueError, IndexError) as error:
                        raise ValueError("XLSX shared string reference is invalid.") from error
                else:
                    value = inline.text if inline is not None else raw
                cells[column] = value or ""
                next_column = column + 1
            values = [cells.get(column, "") for column in range(max(cells, default=-1) + 1)]
            if values:
                rows.append(values)
        if len(rows) < 2 or not all(rows[0]):
            raise ValueError("XLSX requires a nonempty header and at least one row.")
        headers = [str(value).strip().lower() for value in rows[0]]
        if len(set(headers)) != len(headers) or any(not header for header in headers):
            raise ValueError("XLSX headers must be nonempty and unique.")
        import_rows = []
        for number, values in enumerate(rows[1:], start=2):
            if len(values) != len(headers):
                raise ValueError(f"XLSX row {number} has the wrong number of columns.")
            mapped = MappingProxyType(dict(zip(headers, values)))
            import_rows.append(ImportRow(number, mapped, _row_hash(number, mapped)))
        batch = ImportBatch(source, tuple(import_rows), ImportStatus.REVIEW)
        return self._append_batch(batch)

    def import_pdf(self, source_name: str, content: bytes) -> ImportBatch:
        if not isinstance(source_name, str) or not source_name.strip() or not isinstance(content, bytes) or not content:
            raise ValueError("A PDF source name and content are required.")
        source_digest = content_hash(content.hex())
        source = SourceRecord(source_name.strip(), "pdf", source_digest,
                              datetime.now(timezone.utc), Availability.AVAILABLE)
        status = self._existing_source_status(source)
        if status is not None:
            batch = ImportBatch(source, (), status)
            return self._append_batch(batch)
        try:
            from pypdf import PdfReader
            pages = PdfReader(BytesIO(content)).pages
            rows = []
            for page_number, page in enumerate(pages, start=1):
                text = page.extract_text() or ""
                for line_number, line in enumerate(text.splitlines(), start=1):
                    value = line.strip()
                    if value:
                        values = MappingProxyType({"page": str(page_number), "line": value})
                        rows.append(ImportRow(line_number, values, _row_hash(line_number, values)))
        except Exception as error:
            raise ValueError("PDF content could not be extracted for review.") from error
        if not rows:
            raise ValueError("PDF contains no extractable text.")
        batch = ImportBatch(source, tuple(rows), ImportStatus.REVIEW)
        return self._append_batch(batch)
