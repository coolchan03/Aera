"""Focused disk check for the envelope; opaque fixtures are not GnuCash books."""
from datetime import date
import hashlib
from pathlib import Path
import unittest
from uuid import uuid4
from aera.storage import CompanyStore, RevisionConflict

class StorageDiskSmoke(unittest.TestCase):
    def test_durable_publish_receipt_and_consumed_draft(self):
        root = Path(__file__).resolve().parents[1] / ".runtime" / ("storage-smoke-" + uuid4().hex)
        root.mkdir(parents=True)
        path = root / "synthetic.aera"
        meta = {"company_id": str(uuid4()), "name": "Synthetic disk fixture",
                "protection": "plaintext-development", "engine": "test-fixture-only"}
        print("DISK_SMOKE_CREATE_BEGIN", str(path), flush=True)
        store = CompanyStore.create(path, meta, b"opaque fixture before")
        self.assertEqual(CompanyStore(path).read().generation, 0)
        print("DISK_SMOKE_CREATE_REOPEN_OK", flush=True)
        store.save_draft("draft-1", {"description": "synthetic pending entry"}, 0)
        command = str(uuid4())
        request_hash = hashlib.sha256(b"synthetic request").hexdigest()
        args = dict(expected_generation=0, command_id=command, request_hash=request_hash,
                    native_payload=b"opaque fixture after", native_transaction_id=uuid4().hex,
                    actor="synthetic-storage-smoke", posted_on=date(2026, 11, 30),
                    draft_id="draft-1", draft_revision=1)
        print("DISK_SMOKE_PUBLISH_BEGIN", flush=True)
        receipt = store.publish(**args)
        reopened = CompanyStore(path)
        snapshot = reopened.read()
        self.assertEqual(snapshot.generation, 1)
        self.assertEqual(snapshot.native_payload, b"opaque fixture after")
        self.assertEqual(snapshot.payload_hash, hashlib.sha256(snapshot.native_payload).hexdigest())
        self.assertEqual(reopened.get_receipt(command, request_hash), receipt)
        self.assertIsNone(reopened.get_draft("draft-1"))
        self.assertEqual(reopened.publish(**args), receipt)
        with self.assertRaises(RevisionConflict):
            reopened.save_draft("draft-1", {"description": "stale"}, 0)
        args.update(command_id=str(uuid4()), draft_id=None, draft_revision=None)
        with self.assertRaises(RevisionConflict):
            reopened.publish(**args)
        self.assertEqual(len(reopened.audit_events()), 2)
        self.assertEqual(reopened.read().generation, 1)
        print("DISK_SMOKE_REOPEN_IDEMPOTENCY_DRAFT_GUARDS_OK", flush=True)
        # Keep the owned fixture for inspection; never delete recovery files on failure.

if __name__ == "__main__":
    unittest.main()
