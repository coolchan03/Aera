"""Draft lifetime behavior on real SQLite in memory; disk durability is tested separately."""
from contextlib import contextmanager
from datetime import date
import hashlib
import json
import sqlite3
import unittest
from aera.storage import CompanyStore, RevisionConflict

COMPANY = "11111111-1111-4111-8111-111111111111"
COMMAND = "22222222-2222-4222-8222-222222222222"
REQUEST_HASH = hashlib.sha256(b"synthetic draft command").hexdigest()
NATIVE_ID = "cccccccccccccccccccccccccccccccc"

class MemoryEnvelope(CompanyStore):
    """Test-only connection adapter; production still requires a disk company file."""
    def __init__(self):
        super().__init__("P:/synthetic-memory-only.aera")
        self.db = sqlite3.connect(":memory:", isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE company_state(singleton INTEGER PRIMARY KEY, metadata TEXT NOT NULL,
                generation INTEGER NOT NULL, native_payload BLOB NOT NULL,
                payload_hash TEXT NOT NULL, closed_through TEXT);
            CREATE TABLE drafts(draft_id TEXT PRIMARY KEY, revision INTEGER NOT NULL,
                payload TEXT NOT NULL, updated_at TEXT NOT NULL);
            CREATE TABLE retired_draft_ids(draft_id TEXT PRIMARY KEY, command_id TEXT NOT NULL);
            CREATE TABLE audit_events(sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                action TEXT NOT NULL, actor TEXT NOT NULL, occurred_at TEXT NOT NULL,
                generation INTEGER NOT NULL, before_hash TEXT, after_hash TEXT NOT NULL,
                details TEXT NOT NULL);
            CREATE TABLE receipts(command_id TEXT PRIMARY KEY, request_hash TEXT NOT NULL,
                result TEXT NOT NULL);
        """)
        payload = b"opaque native fixture"
        self.db.execute("INSERT INTO company_state VALUES(1,?,0,?,?,NULL)",
            (json.dumps({"company_id": COMPANY}), payload, hashlib.sha256(payload).hexdigest()))

    @contextmanager
    def _connection(self, *, upgrade=False):
        yield self.db

class DraftMemoryTests(unittest.TestCase):
    def setUp(self):
        self.store = MemoryEnvelope()
        self.addCleanup(self.store.db.close)

    def post(self):
        return self.store.publish(expected_generation=0, command_id=COMMAND,
            request_hash=REQUEST_HASH, native_payload=b"posted opaque fixture",
            native_transaction_id=NATIVE_ID, actor="synthetic-test", posted_on=date(2026, 11, 30),
            draft_id="draft-1", draft_revision=1)

    def test_consumed_draft_id_rejects_reuse_and_stale_edit(self):
        self.store.save_draft("draft-1", {"description": "original"}, 0)
        self.post()
        for revision in (0, 1):
            with self.subTest(revision=revision):
                with self.assertRaises(RevisionConflict):
                    self.store.save_draft("draft-1", {"description": "stale"}, revision)
        self.assertIsNone(self.store.get_draft("draft-1"))
        self.assertEqual(self.store.save_draft("draft-2", {"description": "new"}, 0), 1)

    def test_failed_consumption_does_not_retire_or_lose_draft(self):
        self.store.save_draft("draft-1", {"description": "original"}, 0)
        self.store.db.execute("CREATE TRIGGER refuse_consumption BEFORE DELETE ON drafts "
            "BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.post()
        self.assertEqual(self.store.read().generation, 0)
        self.assertEqual(self.store.get_draft("draft-1")["revision"], 1)
        self.assertIsNone(self.store.get_receipt(COMMAND, REQUEST_HASH))
        self.assertEqual(self.store.save_draft("draft-1", {"description": "continued"}, 1), 2)

if __name__ == "__main__":
    unittest.main()
