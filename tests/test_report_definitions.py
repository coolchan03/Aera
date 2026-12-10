import unittest
from datetime import date

from aera.report_definitions import (ReportDefinition, ReportDefinitionBook,
                                     ReportDefinitionError, ReportSnapshot)


class ReportDefinitionTests(unittest.TestCase):
    def test_zero_definition_identity_is_rejected(self):
        with self.assertRaises(ReportDefinitionError):
            ReportDefinitionBook().get("00000000-0000-0000-0000-000000000000")

    def test_saved_definition_and_snapshot_are_reproducible(self):
        book = ReportDefinitionBook()
        definition = book.save("profit", "accrual", date(2026, 1, 1), date(2026, 12, 31), {"department": "sales"})
        snapshot = book.snapshot(definition.definition_id, generation=4, book_hash="a" * 64)
        self.assertEqual(snapshot.definition_id, definition.definition_id)
        self.assertEqual(snapshot.filters["department"], "sales")
        self.assertEqual(book.get(definition.definition_id), definition)
        self.assertEqual(book.definitions, (definition,))
        self.assertEqual(book.snapshots, (snapshot,))
        with self.assertRaises(TypeError):
            definition.filters["department"] = "support"
        with self.assertRaises(TypeError):
            snapshot.filters["department"] = "support"

    def test_direct_definition_and_snapshot_construction_freezes_filters(self):
        definition_filters = {"department": {"value": "sales"}}
        definition = ReportDefinition("definition", "sales", "accrual",
                                      date(2026, 1, 1), date(2026, 12, 31), definition_filters)
        snapshot_filters = {"department": {"value": "sales"}}
        snapshot = ReportSnapshot("definition", 1, "a" * 64, "accrual",
                                  date(2026, 1, 1), date(2026, 12, 31), snapshot_filters)
        definition_filters["department"]["value"] = "support"
        snapshot_filters["department"]["value"] = "support"
        self.assertEqual(definition.filters["department"]["value"], "sales")
        self.assertEqual(snapshot.filters["department"]["value"], "sales")
        with self.assertRaises(TypeError):
            snapshot.filters["department"]["value"] = "other"

    def test_repeating_same_source_snapshot_is_idempotent(self):
        book = ReportDefinitionBook()
        definition = book.save("profit", "accrual", date(2026, 1, 1), date(2026, 12, 31), {})
        first = book.snapshot(definition.definition_id, generation=4, book_hash="a" * 64)
        second = book.snapshot(definition.definition_id, generation=4, book_hash="a" * 64)
        self.assertIs(first, second)
        self.assertEqual(len(book.snapshots), 1)

    def test_invalid_basis_or_period_is_rejected(self):
        with self.assertRaises(ReportDefinitionError):
            ReportDefinitionBook().save("profit", "unknown", date(2026, 1, 1), date(2025, 1, 1), {})

    def test_saved_definition_retains_valid_grouping_dimensions(self):
        definition = ReportDefinitionBook().save(
            "sales", "accrual", date(2026, 1, 1), date(2026, 12, 31),
            {"department": "sales"}, group_by=("customer", "location"))
        self.assertEqual(definition.group_by, ("customer", "location"))
        with self.assertRaises(ReportDefinitionError):
            ReportDefinitionBook().save(
                "sales", "accrual", date(2026, 1, 1), date(2026, 12, 31),
                {}, group_by=("unsupported",))

    def test_filter_dimensions_and_grouping_are_canonical(self):
        definition = ReportDefinitionBook().save(
            "sales", "accrual", date(2026, 1, 1), date(2026, 12, 31),
            {" department ": "sales"}, group_by=(" customer ",))
        self.assertEqual(definition.group_by, ("customer",))
        self.assertEqual(definition.filters["department"], "sales")
        with self.assertRaises(ReportDefinitionError):
            ReportDefinitionBook().save(
                "sales", "accrual", date(2026, 1, 1), date(2026, 12, 31),
                {"unsupported": "value"})

    def test_custom_split_dimensions_can_be_saved_as_filters_and_groups(self):
        definition = ReportDefinitionBook().save(
            "project margin", "accrual", date(2026, 1, 1), date(2026, 12, 31),
            {"custom:grant_code": "G-17"}, group_by=("custom:grant_code", "class"))
        self.assertEqual(definition.filters["custom:grant_code"], "G-17")
        self.assertEqual(definition.group_by, ("custom:grant_code", "class"))

    def test_string_filter_values_are_canonicalized(self):
        definition = ReportDefinitionBook().save(
            "sales", "accrual", date(2026, 1, 1), date(2026, 12, 31),
            {"department": " sales "})
        self.assertEqual(definition.filters["department"], "sales")

    def test_clone_preserves_definition_inputs_with_new_identity(self):
        book = ReportDefinitionBook()
        original = book.save("sales", "accrual", date(2026, 1, 1), date(2026, 12, 31),
                             {"department": "sales"}, group_by=("customer",))
        clone = book.clone(original.definition_id, "sales by customer")
        self.assertNotEqual(clone.definition_id, original.definition_id)
        self.assertEqual(clone.basis, original.basis)
        self.assertEqual(clone.filters, original.filters)
        self.assertEqual(clone.group_by, original.group_by)
        compact_upper = original.definition_id.replace("-", "").upper()
        self.assertIs(book.get(compact_upper), original)
        self.assertIs(book.snapshot(compact_upper, generation=1, book_hash="b" * 64),
                      book.snapshot(original.definition_id, generation=1, book_hash="b" * 64))


if __name__ == "__main__":
    unittest.main()
