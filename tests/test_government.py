import unittest
from types import MappingProxyType

from aera.government import GovernmentBook, GovernmentError


class GovernmentTests(unittest.TestCase):
    def test_modified_accrual_fund_and_government_wide_reconciliation_retain_sources(self):
        book = GovernmentBook()
        book.add_fund("general", "General Fund", " governmental ")
        book.record_activity("activity-1", "general", "revenue", "100.00", "source-1")
        result = book.reconcile_government_wide("general", {"revenue": "100.00"}, "conversion-1")
        self.assertIsInstance(result, MappingProxyType)
        self.assertEqual(result["status"], "reconciled")
        self.assertEqual(result["source_ids"], ("source-1", "conversion-1"))
        self.assertEqual(book.reconciliation_history[0]["fund_id"], "general")
        self.assertEqual(book.funds[0]["fund_id"], "general")
        self.assertEqual(book.activities[0]["source_id"], "source-1")

    def test_unmatched_conversion_and_invalid_fund_type_fail_closed(self):
        book = GovernmentBook()
        with self.assertRaises(GovernmentError):
            book.add_fund("general", "General", "business")
        book.add_fund("general", "General", "governmental")
        book.record_activity("activity-1", "general", "revenue", "100.00", "source-1")
        with self.assertRaises(GovernmentError):
            book.reconcile_government_wide("general", {"revenue": "99.00"}, "conversion-1")

    def test_activity_source_ids_cannot_be_reused(self):
        book = GovernmentBook()
        book.add_fund("general", "General", "governmental")
        book.record_activity("activity-1", "general", "revenue", "1.00", "source-1")
        with self.assertRaises(GovernmentError):
            book.record_activity("activity-2", "general", "expense", "1.00", "source-1")

    def test_conversion_sources_and_account_keys_are_unique(self):
        book = GovernmentBook()
        book.add_fund("general", "General", "governmental")
        book.record_activity("activity-1", "general", "revenue", "1.00", "source-1")
        book.reconcile_government_wide("general", {"revenue": "1.00"}, "conversion-1")
        with self.assertRaises(GovernmentError):
            book.reconcile_government_wide("general", {"revenue": "1.00"}, "conversion-1")
        with self.assertRaises(GovernmentError):
            book.reconcile_government_wide("general", {" revenue ": "1.00", "revenue": "1.00"}, "conversion-2")

    def test_fund_cannot_be_reconciled_against_a_second_conversion_snapshot(self):
        book = GovernmentBook()
        book.add_fund("general", "General", "governmental")
        book.record_activity("activity-1", "general", "revenue", "1.00", "source-1")
        book.reconcile_government_wide("general", {"revenue": "1.00"}, "conversion-1")
        with self.assertRaises(GovernmentError):
            book.reconcile_government_wide("general", {"revenue": "1.00"}, "conversion-2")

    def test_government_wide_reconciliation_accepts_signed_activity_balances(self):
        book = GovernmentBook()
        book.add_fund("general", "General", "governmental")
        book.record_activity("activity-1", "general", "expense", "-100.00", "source-1")
        result = book.reconcile_government_wide("general", {"expense": "-100.00"}, "conversion-1")
        self.assertEqual(result["status"], "reconciled")

    def test_activity_batch_is_atomic(self):
        book = GovernmentBook()
        book.add_fund("general", "General", "governmental")
        with self.assertRaises(GovernmentError):
            book.record_activity_batch((
                {"activity_id": "activity-1", "fund_id": "general", "account": "revenue",
                 "amount": "100.00", "source_id": "source-1"},
                {"activity_id": "activity-2", "fund_id": "general", "account": "revenue",
                 "amount": "bad", "source_id": "source-2"},
            ))
        self.assertEqual(book.activities, ())

    def test_activity_batch_returns_recorded_activities(self):
        book = GovernmentBook()
        book.add_fund("general", "General", "governmental")
        activities = book.record_activity_batch((
            {"activity_id": "activity-1", "fund_id": "general", "account": "revenue",
             "amount": "100.00", "source_id": "source-1"},))
        self.assertEqual(activities[0]["activity_id"], "activity-1")


if __name__ == "__main__":
    unittest.main()
