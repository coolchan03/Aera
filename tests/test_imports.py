import unittest

from aera.imports import ImportInbox, ImportStatus


class ImportInboxTests(unittest.TestCase):
    def test_csv_import_retains_rows_and_source_hash(self):
        inbox = ImportInbox()
        batch = inbox.import_csv(
            "bank.csv", "date,description,amount\n2026-12-01,Coffee,-4.25\n"
        )
        self.assertEqual(batch.status, ImportStatus.REVIEW)
        self.assertEqual(len(batch.rows), 1)
        self.assertEqual(batch.rows[0].values["description"], "Coffee")
        self.assertEqual(len(batch.source.content_hash), 64)

    def test_duplicate_source_is_not_imported_twice(self):
        inbox = ImportInbox()
        first = inbox.import_csv("bank.csv", "date,amount\n2026-12-01,4\n")
        second = inbox.import_csv("renamed.csv", "date,amount\n2026-12-01,4\n")
        self.assertEqual(second.status, ImportStatus.DUPLICATE)
        self.assertEqual(second.source.content_hash, first.source.content_hash)

    def test_malformed_csv_is_rejected_without_batch(self):
        inbox = ImportInbox()
        with self.assertRaises(ValueError):
            inbox.import_csv("bank.csv", "date,amount\n2026-12-01\n")
        self.assertEqual(inbox.batches, ())


if __name__ == "__main__":
    unittest.main()
