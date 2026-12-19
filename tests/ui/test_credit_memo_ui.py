import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from PySide6.QtWidgets import QApplication

from aera import party_book
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.receivables_pages import CreditDialog, DocumentsPage, HistoryPage
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])
CUSTOMER = {"kind": "customer", "name": "Synthetic Customer", "address": "1 Test Way",
            "email": "", "phone": "", "default_terms": "Net 30"}


class CreditMemoUiTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)
        path = Path(self.folder.name) / "synthetic.aera"
        CompanyStore.create(path, {"company_id": str(uuid4()), "name": "Synthetic Company"}, b"synthetic bytes")
        self.win._open(services.open_company(path))
        self.party_id = services.save_party(self.win.workspace, CUSTOMER)["id"]
        self.page = DocumentsPage(self.win)
        self.doc_id = party_book.create_document(CompanyStore(path), "AR", self.party_id, "100.00", "2026-01-05")
        self.page.refresh()

    def test_record_credit_reduces_balance_shown_in_the_table(self):
        self.page.table.selectRow(0)
        self.assertEqual(self.page.table.item(0, 5).text(), "100.00")
        result = self.page.record_credit(self.doc_id, "40.00", "2026-01-10")
        self.assertIsNotNone(result)
        self.assertIn("Credit CM-", self.page.credit_notice.text())
        self.assertEqual(self.page.table.item(0, 5).text(), "60.00")
        self.assertEqual(self.page.table.item(0, 6).text(), "partial")

    def test_over_credit_refusal_is_shown_and_balance_is_unchanged(self):
        self.page.table.selectRow(0)
        self.page.record_credit(self.doc_id, "60.00")
        self.assertIsNone(self.page.record_credit(self.doc_id, "40.01"))
        self.assertIn("Not recorded", self.page.credit_notice.text())
        self.assertIn("exceeds open balance", self.page.credit_notice.text())
        self.assertEqual(self.page.table.item(0, 5).text(), "40.00")

    def test_history_page_lists_credits(self):
        result = self.page.record_credit(self.doc_id, "10.00")
        history = HistoryPage(self.win.workspace, self.party_id)
        self.assertEqual(history.credits.rowCount(), 1)
        self.assertEqual(history.credits.item(0, 0).text(), self.doc_id)
        self.assertEqual(history.credits.item(0, 1).text(), result["credit_id"])
        self.assertEqual(history.credits.item(0, 2).text(), "10.00")
        self.assertEqual(history.documents.item(0, 4).text(), "90.00")

    def test_credit_dialog_reads_amount_and_date(self):
        dialog = CreditDialog()
        dialog.amount.setText(" 12.50 ")
        dialog.posted_on.setText("2026-02-01")
        self.assertEqual(dialog.values(), ("12.50", "2026-02-01"))


if __name__ == "__main__":
    unittest.main()
