import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication, QDialog

from aera.party_book import LEDGER_NOTE
from aera.ui import services
from aera.ui.receivables_pages import DocumentsPage, HistoryPage, PartiesPage, PartyDialog
from aera.ui.shell import MainWindow, NAV
from aera.storage import CompanyStore
from aera.company_records import load_state
from aera.company import CompanyService
from aera.ui.demo import DemoEngine
from uuid import uuid4

APP = QApplication.instance() or QApplication([])

CUSTOMER = {"kind": "customer", "name": "Synthetic Customer", "address": "", "email": "",
            "phone": "", "default_terms": "Net 30"}


def _texts(widget):
    from PySide6.QtWidgets import QLabel
    return "\n".join(label.text() for label in widget.findChildren(QLabel))


class ReceivablesScreenTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name))
        self.addCleanup(self.win.close)
        # a records-only company file: no native engine is needed for records
        path = Path(self.folder.name) / "synthetic.aera"
        CompanyStore.create(path, {"company_id": str(uuid4())}, b"synthetic native bytes")
        self.win.workspace = services.open_company(path)

    def test_nav_lists_the_new_screens(self):
        labels = [label for label, key, _ in NAV]
        self.assertIn("Customers and vendors", labels)
        self.assertIn("Invoices and bills", labels)

    def test_party_dialog_refuses_missing_name_and_keeps_dialog_open(self):
        dialog = PartyDialog(self.win.workspace)
        dialog._save()
        self.assertEqual(dialog.result(), 0)
        self.assertIn("Not saved: name is required", dialog.error.text())
        self.assertEqual(services.list_parties(self.win.workspace), [])

    def test_party_dialog_saves_then_page_lists_it(self):
        dialog = PartyDialog(self.win.workspace)
        dialog.fields["name"].setText("Synthetic Customer")
        dialog.fields["default_terms"].setText("Net 30")
        dialog._save()
        self.assertEqual(dialog.result(), QDialog.Accepted)
        page = PartiesPage(self.win)
        self.assertEqual(page.table.rowCount(), 1)
        self.assertEqual(page.table.item(0, 0).text(), "Synthetic Customer")

    def test_documents_page_shows_refusal_for_incomplete_entries(self):
        services.save_party(self.win.workspace, CUSTOMER)
        page = DocumentsPage(self.win)
        page.doc_amount.setText("0")
        page.create_document()
        self.assertIn("Not created: amount must not be zero", page.create_notice.text())
        page.doc_amount.setText("-10")
        page.create_document()
        self.assertIn("must not be negative", page.create_notice.text())
        page.doc_amount.setText("100.00")
        page.doc_date.setText("")
        page.create_document()
        self.assertIn("date is missing", page.create_notice.text())
        self.assertEqual(services.list_documents(self.win.workspace), [])

    def test_invoice_payment_and_history_are_labelled_not_posted(self):
        services.save_party(self.win.workspace, CUSTOMER)
        page = DocumentsPage(self.win)
        page.doc_amount.setText("1000.00")
        page.doc_date.setText("2026-01-05")
        page.create_document()
        self.assertIn("Pending native until posted", page.create_notice.text())
        self.assertEqual(page.table.rowCount(), 1)
        page.table.selectRow(0)
        page.pay_amount.setText("250.00")
        page.pay_date.setText("2026-01-09")
        page.record_payment()
        self.assertIn("Payment recorded", page.pay_notice.text())
        self.assertEqual(page.table.item(0, 5).text(), "750.00")
        page.open_history()
        history = self.win.tabs.currentWidget()
        self.assertIsInstance(history, HistoryPage)
        self.assertIn("Open balance: 750.00", _texts(history))
        self.assertIn(LEDGER_NOTE, _texts(history))

    def test_post_without_native_engine_is_refused_and_stays_pending(self):
        services.save_party(self.win.workspace, CUSTOMER)
        page = DocumentsPage(self.win)
        page.doc_amount.setText("80.00")
        page.doc_date.setText("2026-01-05")
        page.create_document()
        page.table.selectRow(0)
        page.post_selected()
        self.assertIn("Not posted", page.post_notice.text())
        self.assertIn("pending native", page.post_notice.text())
        self.assertEqual(page.table.item(0, 7).text(), LEDGER_NOTE)

    def test_payment_over_balance_is_refused_visibly(self):
        services.save_party(self.win.workspace, CUSTOMER)
        page = DocumentsPage(self.win)
        page.doc_amount.setText("100.00")
        page.doc_date.setText("2026-01-05")
        page.create_document()
        page.table.selectRow(0)
        page.pay_amount.setText("500.00")
        page.pay_date.setText("2026-01-06")
        page.record_payment()
        self.assertIn("exceeds open balance", page.pay_notice.text())

    def test_deposit_refusals_and_success(self):
        services.save_party(self.win.workspace, CUSTOMER)
        page = DocumentsPage(self.win)
        page.dep_gross.setText("")
        page.dep_date.setText("2026-03-01")
        page.record_deposit()
        self.assertIn("amount is missing", page.dep_notice.text())
        page.dep_gross.setText("0")
        page.record_deposit()
        self.assertIn("must not be zero", page.dep_notice.text())
        page.dep_gross.setText("50.00")
        page.dep_fee.setText("60.00")
        page.record_deposit()
        self.assertIn("cannot exceed", page.dep_notice.text())
        page.dep_fee.setText("0")
        page.dep_date.setText("")
        page.record_deposit()
        self.assertIn("date is missing", page.dep_notice.text())

    def test_no_company_open_refuses_without_writing(self):
        self.win.workspace = None
        page = PartiesPage(self.win)
        self.assertIn("No company is open", page.notice.text())
        with self.assertRaises(Exception):
            services.save_party(None, CUSTOMER)


if __name__ == "__main__":
    unittest.main()
