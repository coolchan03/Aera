import unittest
from datetime import date

from aera.report_definitions import ReportDefinitionBook, ReportDefinitionError


class ReportDefinitionTests(unittest.TestCase):
    def test_saved_definition_and_snapshot_are_reproducible(self):
        book = ReportDefinitionBook()
        definition = book.save("profit", "accrual", date(2026, 1, 1), date(2026, 12, 31), {"department": "sales"})
        snapshot = book.snapshot(definition.definition_id, generation=4, book_hash="a" * 64)
        self.assertEqual(snapshot.definition_id, definition.definition_id)
        self.assertEqual(snapshot.filters["department"], "sales")

    def test_invalid_basis_or_period_is_rejected(self):
        with self.assertRaises(ReportDefinitionError):
            ReportDefinitionBook().save("profit", "unknown", date(2026, 1, 1), date(2025, 1, 1), {})


if __name__ == "__main__":
    unittest.main()
