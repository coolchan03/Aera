import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from PySide6.QtWidgets import QApplication

from aera import email_send, party_book
from aera.collections_reminders import CollectionsError
from aera.email_send import EmailSettings
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.collections_page import CollectionsPage
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])


class FakeTransport:
    def __init__(self):
        self.calls = []

    def __call__(self, settings, password, message):
        self.calls.append((settings, password, message))


class CollectionsPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)
        path = Path(self.folder.name) / "synthetic.aera"
        CompanyStore.create(path, {"company_id": str(uuid4()), "name": "Synthetic Company"}, b"synthetic bytes")
        self.path = path
        self.store = CompanyStore(path)
        self.customer = party_book.save_party(self.store, {
            "kind": "customer", "name": "Synthetic Customer", "address": "1 Test Way",
            "email": "customer@example.test", "phone": "", "default_terms": "Net 10"})["id"]
        party_book.create_document(self.store, "AR", self.customer, "100.00", "2026-01-05")  # due 2026-01-15
        part = party_book.create_document(self.store, "AR", self.customer, "80.00", "2026-01-01", terms="Net 9")
        party_book.record_payment(self.store, part, "30.00", "2026-01-15")  # balance 50.00
        paid = party_book.create_document(self.store, "AR", self.customer, "20.00", "2025-12-01",
                                          terms="Due on receipt")
        party_book.record_payment(self.store, paid, "20.00", "2025-12-05")

    def _open(self):
        self.win.workspace = services.open_company(self.path)
        page = CollectionsPage(self.win)
        page.as_of.setText("2026-02-01")
        page.refresh()
        return page

    def test_no_company_open_shows_message(self):
        page = CollectionsPage(self.win)
        self.assertEqual(page.table.rowCount(), 0)
        self.assertIn("No company is open", page.notice.text())

    def test_overdue_customer_row_and_print_pdf(self):
        page = self._open()
        self.assertEqual(page.table.rowCount(), 1)
        self.assertEqual(page.table.item(0, 0).text(), "Synthetic Customer")
        self.assertEqual(page.table.item(0, 1).text(), "customer@example.test")
        self.assertEqual(page.table.item(0, 2).text(), "2")
        self.assertEqual(page.table.item(0, 3).text(), "2026-01-10")
        self.assertEqual(page.table.item(0, 4).text(), "22")
        self.assertEqual(page.table.item(0, 5).text(), "150.00")
        page.table.selectRow(0)
        self.assertEqual(page.selected_party_id(), self.customer)
        out = Path(self.folder.name) / "reminder.pdf"
        self.assertEqual(page.do_print(self.customer, out), out)
        self.assertTrue(out.read_bytes().startswith(b"%PDF"))
        self.assertIn("Reminder PDF saved to reminder.pdf: 2 invoice(s), total 150.00", page.notice.text())

    def test_print_refusals_show_reason(self):
        page = self._open()
        self.assertIsNone(page.do_print("no-such-party", Path(self.folder.name) / "x.pdf"))
        self.assertIn("No overdue invoices", page.notice.text())
        self.assertIsNone(page.do_print(self.customer, Path(self.folder.name) / "x.pdf", as_of="bad-date"))
        self.assertIn("YYYY-MM-DD", page.notice.text())
        with self.assertRaises(CollectionsError):
            page.selected_party_id()

    def test_email_reminder_uses_config_and_transport(self):
        page = self._open()
        email_send.save_email_settings(Path(self.win.config_folder),
                                       EmailSettings(host="smtp.example.test", port=587, security="starttls",
                                                     username="", sender="billing@example.test"))
        transport = FakeTransport()
        result = page.do_email(self.customer, transport=transport)
        self.assertEqual(result["to"], "customer@example.test")
        self.assertEqual(result["attachments"], ["reminder-Synthetic-Customer.pdf"])
        self.assertIn("Reminder emailed to customer@example.test", page.notice.text())
        self.assertEqual(len(transport.calls), 1)

    def test_as_of_excludes_when_not_yet_due(self):
        page = self._open()
        page.as_of.setText("2026-01-12")
        rows = page.refresh()
        self.assertEqual(len(rows), 1)  # only the invoice due 2026-01-10
        self.assertEqual(page.table.item(0, 0).text(), "Synthetic Customer")


if __name__ == "__main__":
    unittest.main()
