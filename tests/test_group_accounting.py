import unittest
from datetime import date
from types import MappingProxyType

from aera.group_accounting import GroupAccountingError, GroupAccountingBook


class GroupAccountingTests(unittest.TestCase):
    def test_intercompany_entries_reconcile_reciprocal_source_records(self):
        book = GroupAccountingBook()
        book.record("ic-1", "entity-a", "entity-b", "100.00", "USD", date(2026, 12, 1), "source-a")
        book.record("ic-2", "entity-b", "entity-a", "100.00", "USD", date(2026, 12, 2), "source-b")
        result = book.reconcile(" ic-1 ", " ic-2 ")
        self.assertIsInstance(result, MappingProxyType)
        self.assertEqual(result["status"], "reconciled")
        self.assertEqual(result["source_ids"], ("source-a", "source-b"))
        self.assertEqual(book.entries[0].source_id, "source-a")
        self.assertEqual(book.reconciliation_history[0]["entry_ids"], ("ic-1", "ic-2"))
        with self.assertRaises(GroupAccountingError):
            book.reconcile("ic-1", "ic-2")

    def test_consolidation_requires_approved_eliminations_and_retains_provenance(self):
        book = GroupAccountingBook()
        result = book.consolidate(
            {"entity-a": {"cash": "100.00"}, "entity-b": {"cash": "50.00"}},
            ({"account": "cash", "amount": "10.00", "source_id": "elim-1", "approved": True},))
        self.assertEqual(result["accounts"]["cash"], "140.00")
        self.assertEqual(result["eliminations"][0]["source_id"], "elim-1")
        self.assertEqual(book.elimination_history[0]["source_id"], "elim-1")
        with self.assertRaises(GroupAccountingError):
            book.consolidate({"entity-a": {"cash": "1.00"}},
                             ({"account": "cash", "amount": "1.00", "source_id": "elim-2", "approved": False},))
        with self.assertRaises(GroupAccountingError):
            book.consolidate({"entity-a": {"cash": "2.00"}},
                             ({"account": "cash", "amount": "1.00", "source_id": "elim-1", "approved": True},
                              {"account": "cash", "amount": "1.00", "source_id": " elim-1 ", "approved": True}))

    def test_unmatched_or_incompatible_reciprocal_entries_fail_closed(self):
        book = GroupAccountingBook()
        book.record("ic-1", "entity-a", "entity-b", "100.00", "USD", date(2026, 12, 1), "source-a")
        book.record("ic-2", "entity-b", "entity-a", "90.00", "USD", date(2026, 12, 2), "source-b")
        with self.assertRaises(GroupAccountingError):
            book.reconcile("ic-1", "ic-2")
        self.assertEqual([entry.entry_id for entry in book.unmatched()], ["ic-1", "ic-2"])

    def test_reconciled_entries_leave_no_unmatched_records(self):
        book = GroupAccountingBook()
        book.record("ic-1", "entity-a", "entity-b", "100.00", "USD", date(2026, 12, 1), "source-a")
        book.record("ic-2", "entity-b", "entity-a", "100.00", "USD", date(2026, 12, 2), "source-b")
        book.reconcile("ic-1", "ic-2")
        self.assertEqual(book.unmatched(), ())

    def test_consolidation_rejects_reused_eliminations_and_account_collisions(self):
        book = GroupAccountingBook()
        book.consolidate({"entity-a": {" cash ": "100.00"}},
                         ({"account": "cash", "amount": "10.00", "source_id": "elim-1", "approved": True},))
        with self.assertRaises(GroupAccountingError):
            book.consolidate({"entity-a": {"cash": "100.00"}},
                             ({"account": "cash", "amount": "10.00", "source_id": "elim-1", "approved": True},))
        with self.assertRaises(GroupAccountingError):
            book.consolidate({"entity-a": {" cash ": "100.00", "cash": "50.00"}})
        with self.assertRaises(GroupAccountingError):
            GroupAccountingBook().consolidate(
                {"entity-a": {"cash": "100.00"}},
                ({"account": "income", "amount": "10.00", "source_id": "elim-unknown",
                  "approved": True},))

    def test_consolidation_rejects_entity_collisions_after_normalization(self):
        with self.assertRaises(GroupAccountingError):
            GroupAccountingBook().consolidate({" entity-a ": {"cash": "1.00"},
                                               "entity-a": {"cash": "2.00"}})

    def test_consolidation_retains_signed_constituent_balances(self):
        result = GroupAccountingBook().consolidate(
            {"entity-a": {"accounts-payable": "-125.00", "cash": "50.00"}})
        self.assertEqual(result["accounts"]["accounts-payable"], "-125.00")

    def test_intercompany_source_ids_cannot_be_reused(self):
        book = GroupAccountingBook()
        book.record("ic-1", "entity-a", "entity-b", "100.00", "USD", date(2026, 12, 1), "source-a")
        with self.assertRaises(GroupAccountingError):
            book.record("ic-2", "entity-b", "entity-a", "100.00", "USD", date(2026, 12, 2), "source-a")

    def test_intercompany_and_elimination_sources_share_one_namespace(self):
        book = GroupAccountingBook()
        book.record("ic-1", "entity-a", "entity-b", "100.00", "USD", date(2026, 12, 1), "shared-source")
        with self.assertRaises(GroupAccountingError):
            book.consolidate(
                {"entity-a": {"cash": "100.00"}},
                ({"account": "cash", "amount": "10.00", "source_id": "shared-source", "approved": True},))

    def test_intercompany_batch_is_atomic(self):
        book = GroupAccountingBook()
        with self.assertRaises(GroupAccountingError):
            book.record_batch((
                {"entry_id": "ic-1", "source_entity": "entity-a", "target_entity": "entity-b",
                 "amount": "100.00", "currency": "USD", "entry_date": date(2026, 12, 1),
                 "source_id": "source-a"},
                {"entry_id": "ic-2", "source_entity": "entity-b", "target_entity": "entity-a",
                 "amount": "bad", "currency": "USD", "entry_date": date(2026, 12, 2),
                 "source_id": "source-b"},
            ))
        self.assertEqual(book.entries, ())

    def test_intercompany_batch_returns_recorded_entries(self):
        book = GroupAccountingBook()
        entries = book.record_batch((
            {"entry_id": "ic-1", "source_entity": "entity-a", "target_entity": "entity-b",
             "amount": "100.00", "currency": "USD", "entry_date": date(2026, 12, 1),
             "source_id": "source-a"},))
        self.assertEqual(entries[0].entry_id, "ic-1")

    def test_elimination_reversal_preserves_original_and_provenance(self):
        book = GroupAccountingBook()
        book.consolidate(
            {"entity-a": {"cash": "100.00"}},
            ({"account": "cash", "amount": "10.00", "source_id": "elim-1", "approved": True},))
        reversal = book.reverse_elimination("elim-1", "elim-reversal-1")
        self.assertEqual(reversal["source_id"], "elim-1")
        self.assertEqual(reversal["reversal_source_id"], "elim-reversal-1")
        self.assertEqual(book.elimination_history[0]["source_id"], "elim-1")
        self.assertEqual(book.elimination_reversals[0]["amount"], "10.00")
        with self.assertRaises(GroupAccountingError):
            book.reverse_elimination("elim-1", "elim-reversal-2")

    def test_elimination_history_is_immutable(self):
        book = GroupAccountingBook()
        book.consolidate(
            {"entity-a": {"cash": "100.00"}},
            ({"account": "cash", "amount": "10.00", "source_id": "elim-1", "approved": True},))
        history = book.elimination_history
        with self.assertRaises(TypeError):
            history[0]["amount"] = "999.00"
        self.assertEqual(book.elimination_history[0]["amount"], "10.00")


if __name__ == "__main__":
    unittest.main()
