"""Format 3 application records: immutable reconciliations, documents and history."""
from pathlib import Path
import sqlite3
import tempfile
import unittest
from uuid import uuid4

from aera.storage import (CompanyStore, CompanyFormatError, ImmutableRecord, RevisionConflict,
                          FORMAT_VERSION, V3_SCHEMA)

COMPANY = "11111111-1111-4111-8111-111111111111"
META = {"company_id": COMPANY, "name": "Synthetic records", "currency": "USD", "fraction": 100}


def _runtime():
    root = Path(__file__).resolve().parents[1] / ".runtime"
    root.mkdir(exist_ok=True)
    return root


class RecordStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="records-", dir=_runtime())
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "records.aera"
        self.store = CompanyStore.create(self.path, META, b"opaque native fixture")

    def test_new_company_uses_current_format(self):
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], FORMAT_VERSION)

    def test_format_2_file_is_read_without_change_and_upgraded_only_on_write(self):
        with sqlite3.connect(self.path) as db:
            for name in ("app_records", "app_history", "reconciliations", "attachment_links", "attachments"):
                db.execute(f"DROP TABLE {name}")
            db.execute("PRAGMA user_version=2")
        snapshot = self.store.read()
        self.assertEqual(snapshot.native_payload, b"opaque native fixture")
        self.assertEqual(self.store.list_records("rule"), [])
        self.assertIsNone(self.store.get_record("rule", "r1"))
        self.assertEqual(self.store.attachment_links(), [])
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)
        self.store.put_record("rule", "r1", {"a": 1}, expected_revision=0, actor="t")
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], FORMAT_VERSION)
        kept = list(self.path.parent.glob(".aera-backups/*/*.format2-before-upgrade.aera-backup"))
        self.assertEqual(len(kept), 1)
        with sqlite3.connect(kept[0]) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)
        actions = [e["action"] for e in self.store.audit_events()]
        self.assertEqual(actions.count("format.upgraded"), 1)
        self.store.put_record("rule", "r2", {"a": 1}, expected_revision=0, actor="t")
        self.assertEqual([e["action"] for e in self.store.audit_events()].count("format.upgraded"), 1)
        # The upgraded file carries the per-link kind and file name.
        doc, _ = self.store.add_attachment(b"%PDF upgraded", filename="a.pdf", media_type="application/pdf",
                                           kind="other", actor="t")
        self.store.link_attachment(doc, "transaction", "t1", kind="receipt", filename="b.pdf", actor="t")
        row, = self.store.attachment_links()
        self.assertEqual((row["kind"], row["filename"]), ("receipt", "b.pdf"))

    def test_unknown_future_format_is_refused(self):
        with sqlite3.connect(self.path) as db:
            db.execute("PRAGMA user_version=4")
        with self.assertRaises(CompanyFormatError):
            self.store.read()

    def test_records_use_optimistic_revisions_and_audit(self):
        self.assertEqual(self.store.put_record("rule", "r1", {"a": 1}, expected_revision=0, actor="t"), 1)
        with self.assertRaises(RevisionConflict):
            self.store.put_record("rule", "r1", {"a": 2}, expected_revision=0, actor="t")
        self.assertEqual(self.store.put_record("rule", "r1", {"a": 2}, expected_revision=1, actor="t"), 2)
        self.assertEqual(self.store.get_record("rule", "r1")["payload"], {"a": 2})
        self.store.retire_record("rule", "r1", expected_revision=2, actor="t")
        self.assertEqual(self.store.list_records("rule"), [])
        self.assertEqual(len(self.store.list_records("rule", include_retired=True)), 1)
        with self.assertRaises(RevisionConflict):
            self.store.put_record("rule", "r1", {"a": 3}, expected_revision=3, actor="t")
        self.assertIn("record.saved", [e["action"] for e in self.store.audit_events()])

    def test_bad_keys_and_content_are_rejected(self):
        for kind, ident in (("Rule", "x"), ("rule", ""), ("rule", "a b"), ("r" * 41, "x")):
            with self.subTest(kind=kind, ident=ident), self.assertRaises(ValueError):
                self.store.put_record(kind, ident, {}, expected_revision=0, actor="t")
        with self.assertRaises(ValueError):
            self.store.put_record("rule", "x", {"v": float("inf")}, expected_revision=0, actor="t")

    def test_history_is_append_only(self):
        self.store.append_history("valuation", "car", {"value": "100.00"}, actor="t")
        self.store.append_history("valuation", "car", {"value": "90.00"}, actor="t")
        self.assertEqual([h["payload"]["value"] for h in self.store.list_history("valuation", "car")],
                         ["100.00", "90.00"])
        with sqlite3.connect(self.path) as db, self.assertRaises(sqlite3.DatabaseError):
            db.execute("UPDATE app_history SET payload='{}'")
        with sqlite3.connect(self.path) as db, self.assertRaises(sqlite3.DatabaseError):
            db.execute("DELETE FROM app_history")

    def _reconciliation(self, statement_date, previous=None):
        return {"reconciliation_id": str(uuid4()), "account_id": "a" * 32,
                "statement_date": statement_date, "previous_hash": previous, "cleared": []}

    def test_reconciliations_are_chained_and_cannot_change(self):
        first = self.store.add_reconciliation(self._reconciliation("2026-01-31"), actor="t")
        with self.assertRaises(RevisionConflict):
            self.store.add_reconciliation(self._reconciliation("2026-02-28"), actor="t")
        with self.assertRaises(ImmutableRecord):
            self.store.add_reconciliation(self._reconciliation("2026-01-31", first), actor="t")
        second = self.store.add_reconciliation(self._reconciliation("2026-02-28", first), actor="t")
        reports = self.store.list_reconciliations("a" * 32)
        self.assertEqual([r["content_hash"] for r in reports], [first, second])
        for statement in ("UPDATE reconciliations SET content='{}'", "DELETE FROM reconciliations"):
            with sqlite3.connect(self.path) as db, self.assertRaises(sqlite3.DatabaseError):
                db.execute(statement)
        self.assertEqual(len(self.store.list_reconciliations()), 2)

    def test_documents_are_deduplicated_linked_and_kept_after_unlink(self):
        doc, created = self.store.add_attachment(b"%PDF synthetic loan terms", filename="loan.pdf",
                                                 media_type="application/pdf", kind="loan_terms", actor="t")
        self.assertTrue(created)
        again, created = self.store.add_attachment(b"%PDF synthetic loan terms", filename="copy.pdf",
                                                   media_type="application/pdf", kind="loan_terms", actor="t")
        self.assertEqual((again, created), (doc, False))
        link = self.store.link_attachment(doc, "loan", "loan-1", kind="loan_terms", filename="loan.pdf",
                                          actor="t")
        self.assertEqual(self.store.link_attachment(doc, "loan", "loan-1", kind="loan_terms",
                                                    filename="loan.pdf", actor="t"), link)
        self.assertEqual(len(self.store.attachment_links(entity_type="loan", entity_id="loan-1")), 1)
        self.store.unlink_attachment(link, actor="t")
        self.assertEqual(self.store.attachment_links(entity_type="loan", entity_id="loan-1"), [])
        self.assertEqual(self.store.get_attachment(doc)["content"], b"%PDF synthetic loan terms")
        with sqlite3.connect(self.path) as db, self.assertRaises(sqlite3.DatabaseError):
            db.execute("DELETE FROM attachments")

    def test_link_carries_its_own_kind_and_file_name(self):
        doc, _ = self.store.add_attachment(b"%PDF synthetic scan", filename="scan.pdf",
                                           media_type="application/pdf", kind="other", actor="t")
        first = self.store.link_attachment(doc, "transaction", "t1", kind="other", filename="scan.pdf",
                                           actor="t")
        second = self.store.link_attachment(doc, "transaction", "t1", kind="receipt", filename="receipt.pdf",
                                            actor="t")
        self.assertNotEqual(first, second)
        self.assertEqual(self.store.link_attachment(doc, "transaction", "t1", kind="receipt",
                                                    filename="other-name.pdf", actor="t"), second)
        rows = {r["link_id"]: r for r in self.store.attachment_links(entity_type="transaction", entity_id="t1")}
        self.assertEqual(len(rows), 2)
        self.assertEqual((rows[first]["kind"], rows[first]["filename"]), ("other", "scan.pdf"))
        self.assertEqual((rows[second]["kind"], rows[second]["filename"]), ("receipt", "receipt.pdf"))
        # The stored file keeps its first-upload kind and name for the audit trail.
        self.assertEqual((rows[second]["stored_kind"], rows[second]["stored_filename"]), ("other", "scan.pdf"))
        self.assertEqual(self.store.get_attachment(doc)["kind"], "other")
        for kind, name in (("", "a.pdf"), ("k" * 41, "a.pdf"), ("receipt", ""), ("receipt", "bad\nname"),
                           (None, "a.pdf"), ("receipt", "n" * 256)):
            with self.subTest(kind=kind, name=name), self.assertRaises(ValueError):
                self.store.link_attachment(doc, "transaction", "t2", kind=kind, filename=name, actor="t")
        self.assertEqual(self.store.attachment_links(entity_type="transaction", entity_id="t2"), [])

    def test_document_limits(self):
        for content, name in ((b"", "a.pdf"), (b"x", ""), (b"x", "bad\nname")):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.store.add_attachment(content, filename=name, media_type="application/pdf",
                                          kind="receipt", actor="t")


if __name__ == "__main__":
    unittest.main()
