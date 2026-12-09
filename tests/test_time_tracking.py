import unittest
from datetime import date

from aera.time_tracking import TimeEntryBook, TimeTrackingError


class TimeEntryTests(unittest.TestCase):
    def test_job_summary_uses_only_approved_entries_and_preserves_cost_code_sources(self):
        book = TimeEntryBook()
        book.record_entry("entry-1", "employee-1", "job-1", "labor", "5.50", "32.00",
                          date(2026, 2, 2), "timesheet-1", billable=True)
        book.record_entry("entry-2", "subcontractor-1", "job-1", "electrical", "2.00", "55.00",
                          date(2026, 2, 3), "field-ticket-1", billable=False)
        book.approve("entry-1", "manager-1", date(2026, 2, 4))

        result = book.summarize("job-1", period_start=date(2026, 2, 1),
                                period_end=date(2026, 2, 28))

        self.assertEqual(result["approved_hours"], "5.50")
        self.assertEqual(result["pending_hours"], "2.00")
        self.assertEqual(result["estimated_loaded_labor_cost"], "176.00")
        self.assertEqual(result["approved_hours_by_code"], {"labor": "5.50"})
        self.assertEqual(result["source_ids"], ("timesheet-1",))
        self.assertFalse(result["complete"])

    def test_time_entry_approval_is_idempotent_and_source_ids_are_unique(self):
        book = TimeEntryBook()
        book.record_entry("entry-1", "employee-1", "job-1", "labor", "1.00", "20.00",
                          date(2026, 2, 2), "timesheet-1")
        self.assertEqual(book.approve("entry-1", "manager-1", date(2026, 2, 3)).status, "approved")
        self.assertEqual(book.approve("entry-1", "manager-1", date(2026, 2, 3)).status, "approved")
        with self.assertRaises(TimeTrackingError):
            book.record_entry("entry-2", "employee-2", "job-1", "labor", "1.00", "20.00",
                              date(2026, 2, 2), "timesheet-1")
