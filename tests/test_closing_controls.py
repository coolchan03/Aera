import tempfile
import unittest
from datetime import date
from pathlib import Path
import sqlite3
from contextlib import closing

from aera.accounting_controls import (ClosingControlBook, ClosingControlError,
                                      SQLiteClosingControlStore)


class ClosingControlBookTests(unittest.TestCase):
    def test_checklists_workpapers_notes_and_dimension_history_reopen(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "closing.sqlite"
            store = SQLiteClosingControlStore(path)
            book = ClosingControlBook(store, "company-1", create=True)
            book.create_checklist("close-2026", date(2026, 12, 31), "controller",
                                  ("bank", "payroll"), source_id="close-source")
            book.complete_checklist_task("close-2026", "bank")
            book.complete_checklist_task("close-2026", "payroll")
            book.finalize_checklist("close-2026")
            workpaper = book.record_workpaper(
                "cash-tieout", date(2026, 12, 31), "bank-reconciliation",
                {"ledger_cents": 12525, "statement_cents": 12525},
                source_ids=("statement-1",), author="controller")
            note = book.record_note("close-note", date(2026, 12, 31),
                                    "Cash tie-out verified.", "controller",
                                    source_id="note-source")
            book.assign_dimension("txn-1", "location", "North shop",
                                  date(2026, 11, 1), source_id="dimension-1", actor="bookkeeper")
            book.assign_dimension("txn-1", "location", "South shop",
                                  date(2026, 12, 1), source_id="dimension-2", actor="controller")

            reopened = ClosingControlBook(store, "company-1")

            self.assertEqual(reopened.checklists[-1].status, "finalized")
            self.assertEqual(reopened.workpapers, (workpaper,))
            self.assertEqual(reopened.notes, (note,))
            self.assertEqual(reopened.dimension_as_of("txn-1", "location", date(2026, 11, 30))["value"],
                             "North shop")
            self.assertEqual(reopened.dimension_as_of("txn-1", "location", date(2026, 12, 31))["value"],
                             "South shop")
            self.assertEqual(len(reopened.dimension_history), 2)
            self.assertEqual(reopened.dimension_as_of("txn-1", "location", date(2026, 10, 31)), None)
            with self.assertRaises(ClosingControlError):
                reopened.dimension_as_of(None, "location", date(2026, 12, 31))

    def test_stale_writer_cannot_overwrite_close_control_history(self):
        with tempfile.TemporaryDirectory() as folder:
            store = SQLiteClosingControlStore(Path(folder) / "closing.sqlite")
            first = ClosingControlBook(store, "company-1", create=True)
            stale = ClosingControlBook(store, "company-1")
            first.record_note("note-1", date(2026, 12, 31), "First note", "reviewer")
            with self.assertRaises(ClosingControlError):
                stale.record_note("note-2", date(2026, 12, 31), "Stale note", "reviewer")
            self.assertEqual(stale.notes, ())
            self.assertEqual(len(ClosingControlBook(store, "company-1").notes), 1)

    def test_tampered_close_control_snapshot_fails_closed(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "closing.sqlite"
            store = SQLiteClosingControlStore(path)
            ClosingControlBook(store, "company-1", create=True)
            with closing(sqlite3.connect(path)) as connection:
                with connection:
                    connection.execute("UPDATE closing_control_state SET payload=?", ("{}",))
            with self.assertRaisesRegex(ClosingControlError, "integrity"):
                ClosingControlBook(store, "company-1")


if __name__ == "__main__":
    unittest.main()
