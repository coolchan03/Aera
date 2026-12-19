import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from aera import attachment_store
from aera.attachments import AttachmentError
from aera.postings import record_posting
from aera.storage import CompanyStore


class AttachmentStoreTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        self.store = CompanyStore.create(self.path, {"company_id": str(uuid4())}, b"synthetic native bytes")
        command = SimpleNamespace(command_id="tx-1", posted_on="2026-02-01", description="Synthetic payment",
                                  splits=[SimpleNamespace(account_id="a" * 32, value="10.00"),
                                          SimpleNamespace(account_id="b" * 32, value="-10.00")])
        record_posting(self.store, command)
        self.store = CompanyStore(self.path)

    def test_add_list_get_and_remove_round_trip_across_reopen(self):
        data = b"synthetic receipt bytes \x00\x01"
        meta = attachment_store.add_attachment(self.store, "tx-1", "att-1", "receipt.pdf", data)
        self.assertEqual(meta["file_name"], "receipt.pdf")
        self.assertEqual(meta["size"], len(data))
        reopened = CompanyStore(self.path)
        listed = attachment_store.list_attachments(reopened)
        self.assertEqual(listed["tx-1"][0]["attachment_id"], "att-1")
        self.assertEqual(attachment_store.get_attachment(reopened, "tx-1", "att-1"), data)
        removed = attachment_store.remove_attachment(reopened, "tx-1", "att-1")
        self.assertEqual(removed["attachment_id"], "att-1")
        self.assertEqual(attachment_store.list_attachments(CompanyStore(self.path)), {})
        with self.assertRaises(AttachmentError):
            attachment_store.get_attachment(CompanyStore(self.path), "tx-1", "att-1")

    def test_multiple_attachments_keep_order_and_other_transactions_are_untouched(self):
        attachment_store.add_attachment(self.store, "tx-1", "a1", "one.txt", b"one")
        attachment_store.add_attachment(self.store, "tx-1", "a2", "two.txt", b"two")
        self.assertEqual([e["file_name"] for e in attachment_store.attachments_for(self.store, "tx-1")],
                         ["one.txt", "two.txt"])
        attachment_store.remove_attachment(self.store, "tx-1", "a1")
        self.assertEqual([e["attachment_id"] for e in attachment_store.attachments_for(self.store, "tx-1")],
                         ["a2"])

    def test_refusals_save_nothing(self):
        attachment_store.add_attachment(self.store, "tx-1", "a1", "one.txt", b"same")
        before = self.store.load_records()
        cases = [
            ("tx-1", "a1", "other.txt", b"different"),      # reused id
            ("tx-1", "a2", "copy.txt", b"same"),            # identical content
            ("tx-1", "a3", "../escape.txt", b"new"),        # unsafe name
            ("tx-1", "a4", "empty.txt", b""),               # empty content
            ("tx-1", "a5", "big.bin", b"x" * (attachment_store.MAX_ATTACHMENT_BYTES + 1)),
            ("tx-missing", "a6", "other.txt", b"other"),    # unknown transaction
        ]
        for tx, aid, name, data in cases:
            with self.subTest(name=name, aid=aid):
                with self.assertRaises(AttachmentError):
                    attachment_store.add_attachment(self.store, tx, aid, name, data)
        self.assertEqual(self.store.load_records(), before)

    def test_tampered_content_or_hash_is_refused_on_read(self):
        attachment_store.add_attachment(self.store, "tx-1", "a1", "one.txt", b"original")
        raw = json.loads(self.store.load_records())
        raw["attachments"]["tx-1"][0]["data"] = "bW9kaWZpZWQ="  # "modified"
        self.store.save_records(json.dumps(raw, sort_keys=True, separators=(",", ":")))
        with self.assertRaises(AttachmentError):
            attachment_store.get_attachment(CompanyStore(self.path), "tx-1", "a1")
        with self.assertRaises(AttachmentError):
            attachment_store.list_attachments(CompanyStore(self.path))

    def test_removing_a_missing_attachment_is_refused(self):
        with self.assertRaises(AttachmentError):
            attachment_store.remove_attachment(self.store, "tx-1", "missing")


if __name__ == "__main__":
    unittest.main()
