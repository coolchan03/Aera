import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from PySide6.QtWidgets import QApplication

from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.shell import MainWindow
from aera.ui.time_page import STATUS, TimeEntryDialog, TimePage

APP = QApplication.instance() or QApplication([])
CUSTOMER = {"kind": "customer", "name": "Synthetic Customer", "address": "1 Test Way", "email": "",
            "phone": "", "default_terms": "Net 30"}


def fields(customer_id, **overrides):
    values = {"date": "2026-01-05", "person": "Alex Worker", "customer_id": customer_id,
              "description": "Synthetic design work", "hours": "1.25", "rate": "80.00", "billable": True}
    values.update(overrides)
    return values


class TimePageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.config = Path(self.folder.name) / "config"
        self.win = MainWindow(self.config)
        self.addCleanup(self.win.close)
        path = Path(self.folder.name) / "synthetic.aera"
        CompanyStore.create(path, {"company_id": str(uuid4()), "name": "Synthetic Company"},
                            b"synthetic bytes")
        self.win.workspace = services.open_company(path)
        self.customer = services.save_party(self.win.workspace, CUSTOMER)["id"]
        self.page = TimePage(self.win)

    def test_page_explains_what_is_saved_and_handles_no_company(self):
        empty = MainWindow(Path(self.folder.name) / "empty-config")
        self.addCleanup(empty.close)
        page = TimePage(empty)
        self.assertEqual(page.status.text(), STATUS)
        self.assertIn("No company is open", page.notice.text())
        self.assertEqual(page.table.rowCount(), 0)
        for label in ("New entry...", "Delete entry", "Invoice unbilled time..."):
            self.assertIn(label, page.buttons)

    def test_demo_company_is_labelled_demo(self):
        self.win.load_demo_company()
        page = TimePage(self.win)
        self.assertTrue(page.status.text().startswith("[DEMO] "))

    def test_create_lists_rows_and_persists(self):
        saved = self.page.do_create(fields(self.customer))
        self.assertIsNotNone(saved)
        self.assertIn("Time entry saved", self.page.notice.text())
        entry_id = self.page.table.item(0, 0).data(256)  # Qt.UserRole
        self.assertEqual(entry_id, saved["entry_id"])
        self.assertEqual(self.page.table.rowCount(), 1)
        row = [self.page.table.item(0, c).text() for c in range(9)]
        self.assertEqual(row, ["2026-01-05", "Alex Worker", "Synthetic Customer", "Synthetic design work",
                               "1.25", "80.00", "100.00", "yes", ""])

        internal = self.page.do_create(fields("", description="Internal meeting", hours="2", rate="50.00",
                                              billable=False))
        self.assertIsNotNone(internal)
        self.assertEqual(self.page.table.rowCount(), 2)
        self.assertEqual(self.page.table.item(1, 2).text(), "")
        self.assertEqual(self.page.table.item(1, 6).text(), "0.00")
        self.assertEqual(self.page.table.item(1, 7).text(), "no")

        reopened = MainWindow(self.config)
        self.addCleanup(reopened.close)
        reopened._open(services.open_company(Path(self.folder.name) / "synthetic.aera"))
        second = TimePage(reopened)
        self.assertEqual(second.table.rowCount(), 2)
        self.assertEqual(second.table.item(0, 5).text(), "80.00")

    def test_invoice_unbilled_time_creates_saved_invoice_and_marks_rows(self):
        self.page.do_create(fields(self.customer, date="2026-01-05"))
        self.page.do_create(fields(self.customer, date="2026-01-06", description="Follow-up", hours="1",
                                  rate="40.00"))
        self.page.do_create(fields("", billable=False, description="Admin", hours="1", rate="10.00"))
        invoice_id = self.page.do_invoice(self.customer, "2026-02-01", "Net 10")
        self.assertEqual(invoice_id, "INV-0001")
        self.assertIn("Invoice INV-0001 created from 2 time entry(ies)", self.page.notice.text())
        self.assertIn("nothing was posted", self.page.notice.text())
        self.assertEqual(self.page.table.item(0, 8).text(), "INV-0001")
        self.assertEqual(self.page.table.item(1, 8).text(), "INV-0001")
        self.assertEqual(self.page.table.item(2, 8).text(), "")
        documents = services.list_documents(self.win.workspace, "AR")
        self.assertEqual(len(documents), 1)
        self.assertEqual(documents[0]["total"], "140.00")
        self.assertEqual(documents[0]["terms"], "Net 10")
        self.assertEqual(documents[0]["due_on"], "2026-02-11")
        self.assertEqual(len(documents[0]["lines"]), 2)
        self.assertIsNone(self.page.do_invoice(self.customer, "2026-02-02"))
        self.assertIn("Invoice not created", self.page.notice.text())
        self.assertIn("No unbilled billable time", self.page.notice.text())

    def test_delete_rules_and_refusals_are_shown(self):
        self.assertIsNone(self.page.do_create(fields(self.customer, hours="0")))
        self.assertIn("Time entry not saved", self.page.notice.text())
        self.assertIsNone(self.page.do_create(fields("", billable=True)))
        self.assertIn("needs a customer", self.page.notice.text())
        self.assertEqual(self.page.table.rowCount(), 0)

        entry = self.page.do_create(fields(self.customer))
        self.assertIsNotNone(self.page.do_delete(entry["entry_id"]))
        self.assertIn("Time entry deleted", self.page.notice.text())
        self.assertEqual(self.page.table.rowCount(), 0)
        self.assertIsNone(self.page.do_delete(entry["entry_id"]))
        self.assertIn("Time entry not deleted", self.page.notice.text())

        kept = self.page.do_create(fields(self.customer))
        self.page.do_invoice(self.customer, "2026-02-01")
        self.assertIsNone(self.page.do_delete(kept["entry_id"]))
        self.assertIn("cannot be deleted", self.page.notice.text())
        self.assertEqual(self.page.table.rowCount(), 1)

    def test_entry_dialog_collects_values(self):
        parties = services.list_parties(self.win.workspace)
        dialog = TimeEntryDialog(parties)
        dialog.person.setText("Bo")
        dialog.description.setText("Review")
        dialog.hours.setText("2")
        dialog.rate.setText("60")
        dialog.customer.setCurrentIndex(dialog.customer.findData(self.customer))
        self.assertEqual(dialog.values(), {"date": dialog.date.text(), "person": "Bo",
                                           "customer_id": self.customer, "description": "Review",
                                           "hours": "2", "rate": "60", "billable": True})


if __name__ == "__main__":
    unittest.main()
