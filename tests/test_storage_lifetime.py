"""Regression: a consumed draft ID may not create a fresh revision lifetime."""
from pathlib import Path
import tempfile
import unittest
from datetime import date
from aera.storage import CompanyStore, RevisionConflict
from test_storage import META, HASH, NATIVE_ID
from test_validation import COMMAND

class DraftLifetimeTests(unittest.TestCase):
    def test_consumed_id_cannot_be_reused_by_new_or_stale_editor(self):
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        with tempfile.TemporaryDirectory(prefix="draft-lifetime-", dir=runtime) as tmp:
            store = CompanyStore.create(Path(tmp) / "synthetic.aera", META, b"opaque fixture v1")
            store.save_draft("draft-1", {"description": "original"}, 0)
            store.publish(expected_generation=0, command_id=COMMAND, request_hash=HASH,
                native_payload=b"opaque fixture v2", native_transaction_id=NATIVE_ID,
                actor="synthetic-test", posted_on=date(2026, 11, 30),
                draft_id="draft-1", draft_revision=1)
            for old_revision in (0, 1):
                with self.subTest(old_revision=old_revision):
                    with self.assertRaises(RevisionConflict):
                        store.save_draft("draft-1", {"description": "stale or reused"}, old_revision)
            self.assertIsNone(store.get_draft("draft-1"))
            self.assertEqual(store.save_draft("draft-2", {"description": "new entry"}, 0), 1)
            self.assertEqual(store.read().generation, 1)

if __name__ == "__main__":
    unittest.main()
