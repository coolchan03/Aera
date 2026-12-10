import unittest
from datetime import date, datetime
from types import MappingProxyType

from aera.reconciliation import ReconciliationBook, ReconciliationError


class ReconciliationTests(unittest.TestCase):
    def test_transaction_change_reports_all_completed_and_open_statement_impacts(self):
        book = ReconciliationBook()
        first = book.start("bank-1", date(2026, 12, 1), "100.00", "125.00")
        book.match(first.statement_id, "txn-source", "25.00", "bank-row-1")
        book.finish(first.statement_id)
        second = book.start("bank-1", date(2027, 1, 1), "125.00", "120.00")
        book.match(second.statement_id, "txn-source", "-5.00", "bank-row-2")

        impacts = book.transaction_change_impact(" txn-source ")

        self.assertEqual([item["statement_id"] for item in impacts],
                         [first.statement_id, second.statement_id])
        self.assertEqual([item["matched_amount"] for item in impacts], ["25.00", "-5.00"])
        self.assertEqual([item["status"] for item in impacts], ["reconciled", "in_progress"])
        self.assertTrue(all(item["requires_review"] for item in impacts))

    def test_zero_statement_identity_is_rejected(self):
        book = ReconciliationBook()
        with self.assertRaises(ReconciliationError):
            book.match("00000000-0000-0000-0000-000000000000",
                       "txn-1", "1.00", "bank-row-1")

    def test_statement_dates_require_calendar_dates(self):
        book = ReconciliationBook()
        with self.assertRaises(ReconciliationError):
            book.start("bank-1", datetime(2026, 12, 1, 12), "0", "0")

    def test_completeness_requires_an_explicit_source_collection(self):
        book = ReconciliationBook()
        statement = book.start("bank-1", date(2026, 12, 1), "0", "0")
        with self.assertRaises(ReconciliationError):
            book.check_completeness(statement.statement_id, None)

    def test_statement_reconciles_when_matched_activity_ties_out(self):
        book = ReconciliationBook()
        statement = book.start("bank-1", date(2026, 12, 1), "100.00", "125.00")
        book.match(statement.statement_id, "txn-1", "25.00", "bank-row-1")
        result = book.finish(statement.statement_id)
        self.assertEqual(result.status, "reconciled")
        self.assertEqual(result.calculated_end, "125.00")

    def test_statement_can_retain_unique_source_evidence(self):
        book = ReconciliationBook()
        statement = book.start("bank-1", date(2026, 12, 1), "100.00", "125.00",
                               source_id="statement-source-1")
        self.assertEqual(statement.source_id, "statement-source-1")
        with self.assertRaises(ReconciliationError):
            book.start("bank-2", date(2026, 12, 1), "0", "0",
                       source_id="statement-source-1")

    def test_duplicate_bank_source_is_rejected(self):
        book = ReconciliationBook()
        statement = book.start("bank-1", date(2026, 12, 1), "0", "10")
        self.assertEqual(book.statements, (statement,))
        book.match(statement.statement_id, "txn-1", "10", "bank-row-1")
        with self.assertRaises(ReconciliationError):
            book.match(statement.statement_id, "txn-2", "10", "bank-row-1")

    def test_statement_balances_are_canonicalized(self):
        book = ReconciliationBook()
        statement = book.start("bank-1", date(2026, 12, 1), " 100.500 ", "125.5000")
        self.assertEqual(statement.beginning, "100.500")
        self.assertEqual(statement.expected_end, "125.5000")

    def test_duplicate_account_statement_date_is_rejected(self):
        book = ReconciliationBook()
        book.start(" bank-1 ", date(2026, 12, 1), "0", "10")
        with self.assertRaises(ReconciliationError):
            book.start("bank-1", date(2026, 12, 1), "0", "10")

    def test_duplicate_transaction_id_is_rejected_within_statement(self):
        book = ReconciliationBook()
        statement = book.start("bank-1", date(2026, 12, 1), "0", "10")
        book.match(statement.statement_id, "txn-1", "10", "bank-row-1")
        with self.assertRaises(ReconciliationError):
            book.match(statement.statement_id, "txn-1", "10", "bank-row-2")

    def test_unmatched_statement_reports_difference(self):
        book = ReconciliationBook()
        statement = book.start("bank-1", date(2026, 12, 1), "0", "10")
        result = book.finish(statement.statement_id)
        self.assertEqual(result.status, "unreconciled")
        self.assertEqual(result.difference, "-10")

    def test_statement_completeness_reports_missing_expected_sources(self):
        book = ReconciliationBook()
        statement = book.start("bank-1", date(2026, 12, 1), "0", "10")
        book.match(statement.statement_id, "txn-1", "10", "bank-row-1")
        completeness = book.check_completeness(
            statement.statement_id, ("bank-row-1", "bank-row-2"))
        self.assertEqual(completeness["complete"], False)
        self.assertEqual(completeness["missing_source_ids"], ("bank-row-2",))
        self.assertIsInstance(completeness, MappingProxyType)
        with self.assertRaises(TypeError):
            completeness["complete"] = True

    def test_finish_retains_missing_sources_and_marks_result_incomplete(self):
        book = ReconciliationBook()
        statement = book.start("bank-1", date(2026, 12, 1), "0", "10")
        book.match(statement.statement_id, "txn-1", "10", "bank-row-1")
        result = book.finish(statement.statement_id, ("bank-row-1", "bank-row-2"))
        self.assertEqual(result.status, "incomplete")
        self.assertEqual(result.missing_source_ids, ("bank-row-2",))

    def test_finish_retains_permanent_reconciliation_history(self):
        book = ReconciliationBook()
        statement = book.start("bank-1", date(2026, 12, 1), "0", "10")
        book.match(statement.statement_id, "txn-1", "10", "bank-row-1")
        result = book.finish(statement.statement_id)
        self.assertEqual(book.history[0], result)

    def test_finish_is_idempotent_for_same_statement(self):
        book = ReconciliationBook()
        statement = book.start("bank-1", date(2026, 12, 1), "0", "10")
        book.match(statement.statement_id, "txn-1", "10", "bank-row-1")
        first = book.finish(statement.statement_id)
        second = book.finish(statement.statement_id)
        self.assertEqual(first, second)
        self.assertEqual(len(book.history), 1)

    def test_finished_statement_cannot_be_modified(self):
        book = ReconciliationBook()
        statement = book.start("bank-1", date(2026, 12, 1), "0", "10")
        book.match(statement.statement_id, "txn-1", "10", "bank-row-1")
        book.finish(statement.statement_id)
        with self.assertRaises(ReconciliationError):
            book.match(statement.statement_id, "txn-2", "1", "bank-row-2")

    def test_matches_exposes_defensive_statement_workpaper_rows(self):
        book = ReconciliationBook()
        statement = book.start("bank-1", date(2026, 12, 1), "0", "10")
        book.match(statement.statement_id, "txn-1", "10", "bank-row-1")
        rows = book.matches(statement.statement_id)
        self.assertEqual(rows, ({"transaction_id": "txn-1", "amount": "10", "source_id": "bank-row-1"},))
        self.assertIsInstance(rows[0], MappingProxyType)
        with self.assertRaises(TypeError):
            rows[0]["amount"] = "tampered"
        self.assertEqual(book.matches(statement.statement_id)[0]["amount"], "10")

    def test_statement_ids_are_normalized_across_lifecycle_operations(self):
        book = ReconciliationBook()
        statement = book.start("bank-1", date(2026, 12, 1), "0", "10")
        compact = statement.statement_id.replace("-", "").upper()
        book.match(compact, "txn-1", "10", "bank-row-1")
        self.assertEqual(book.finish(compact).status, "reconciled")
        self.assertEqual(book.matches(compact)[0]["transaction_id"], "txn-1")

    def test_match_batch_is_atomic(self):
        book = ReconciliationBook()
        statement = book.start("bank-1", date(2026, 12, 1), "0", "10")
        with self.assertRaises(ReconciliationError):
            book.match_batch(statement.statement_id, (
                {"transaction_id": "txn-1", "amount": "10", "source_id": "row-1"},
                {"transaction_id": "txn-2", "amount": "1", "source_id": "row-1"},
            ))
        self.assertEqual(book.matches(statement.statement_id), ())

    def test_match_batch_returns_defensive_rows(self):
        book = ReconciliationBook()
        statement = book.start("bank-1", date(2026, 12, 1), "0", "10")
        rows = book.match_batch(statement.statement_id, (
            {"transaction_id": "txn-1", "amount": "10", "source_id": "row-1"},))
        self.assertEqual(rows[0]["transaction_id"], "txn-1")
        with self.assertRaises(TypeError):
            rows[0]["amount"] = "tampered"


if __name__ == "__main__":
    unittest.main()
