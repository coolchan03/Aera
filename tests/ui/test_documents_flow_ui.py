import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from PySide6.QtWidgets import QApplication

from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.receivables_pages import DocumentsPage, HistoryPage
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])
CUSTOMER = {"kind": "customer", "name": "Synthetic Customer", "address": "1 Test Way",
            "email": "", "phone": "", "default_terms": "Net 30"}


class DocumentsFlowUiTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name))
        self.addCleanup(self.win.close)
        path = Path(self.folder.name) / "synthetic.aera"
        CompanyStore.create(path, {"company_id": str(uuid4()), "name": "Synthetic Company"}, b"synthetic bytes")
        self.win.workspace = services.open_company(path)
        self.party_id = services.save_party(self.win.workspace, CUSTOMER)["id"]
        self.page = DocumentsPage(self.win)

    def test_create_with_lines_and_terms_saves_number_due_date_and_lines(self):
        self.page.doc_date.setText("2026-01-05")
        self.page.doc_terms.setText("Net 10")
        self.page.add_line("Consulting", "600.00")
        self.page.add_line("Supplies", "400.00")
        self.assertEqual(self.page.line_total.text(), "Line total: 1000.00")
        self.page.create_document()
        self.assertIn("Created INV-0001", self.page.create_notice.text())
        self.assertEqual(self.page.table.rowCount(), 1)
        self.assertEqual(self.page.table.item(0, 0).text(), "INV-0001")
        self.assertEqual(self.page.line_table.rowCount(), 0)
        row = services.list_documents(self.win.workspace)[0]
        self.assertEqual(row["total"], "1000.00")
        self.assertEqual(row["terms"], "Net 10")
        self.assertEqual(row["due_on"], "2026-01-15")
        self.assertEqual(row["lines"], [("Consulting", "600.00"), ("Supplies", "400.00")])
        self.assertEqual(row["number"], "INV-0001")

    def test_blank_terms_and_amount_use_defaults_from_party_and_lines(self):
        self.page.doc_date.setText("2026-01-05")
        self.page.add_line("Service", "125.50")
        self.page.create_document()
        row = services.list_documents(self.win.workspace)[0]
        self.assertEqual(row["total"], "125.50")
        self.assertEqual(row["terms"], "Net 30")
        self.assertEqual(row["due_on"], "2026-02-04")

    def test_line_and_terms_refusals_are_shown_and_save_nothing(self):
        self.page.doc_date.setText("2026-01-05")
        self.page.doc_amount.setText("150.00")
        self.page.add_line("A", "100.00")
        self.page.create_document()
        self.assertIn("Not created: lines add up to 100.00 but the total is 150.00", self.page.create_notice.text())
        self.page.doc_amount.setText("")
        self.page.doc_terms.setText("whenever")
        self.page.create_document()
        self.assertIn("terms 'whenever' are not understood", self.page.create_notice.text())
        self.page.doc_terms.setText("")
        self.page.doc_due.setText("2026-01-04")
        self.page.create_document()
        self.assertIn("cannot be before the document date", self.page.create_notice.text())
        self.assertEqual(services.list_documents(self.win.workspace), [])

    def test_remove_line_updates_total(self):
        self.page.add_line("A", "10.00")
        self.page.add_line("B", "5.00")
        self.page.line_table.selectRow(0)
        self.page.remove_line()
        self.assertEqual(self.page.line_items(), [("B", "5.00")])
        self.assertEqual(self.page.line_total.text(), "Line total: 5.00")

    def test_history_prints_document_and_statement_pdfs(self):
        self.page.doc_date.setText("2026-01-05")
        self.page.doc_amount.setText("1000.00")
        self.page.add_line("Consulting", "600.00")
        self.page.add_line("Supplies", "400.00")
        self.page.create_document()
        history = HistoryPage(self.win.workspace, self.party_id)
        self.assertEqual(history.documents.item(0, 0).text(), "INV-0001")
        doc_path = Path(self.folder.name) / "invoice.pdf"
        self.assertEqual(history.do_print_document("INV-0001", doc_path), doc_path)
        self.assertTrue(doc_path.read_bytes().startswith(b"%PDF"))
        self.assertIn("PDF saved to invoice.pdf", history.print_notice.text())
        statement_path = Path(self.folder.name) / "statement.pdf"
        self.assertEqual(history.do_statement_pdf(self.party_id, statement_path), statement_path)
        self.assertTrue(statement_path.read_bytes().startswith(b"%PDF"))
        self.assertIn("Statement PDF saved to statement.pdf", history.print_notice.text())
        self.assertIsNone(history.do_print_document("INV-9999", Path(self.folder.name) / "missing.pdf"))
        self.assertIn("Not printed", history.print_notice.text())
        self.assertFalse((Path(self.folder.name) / "missing.pdf").exists())

    def test_print_to_a_bad_path_is_refused_with_a_message(self):
        self.page.doc_date.setText("2026-01-05")
        self.page.doc_amount.setText("10.00")
        self.page.create_document()
        history = HistoryPage(self.win.workspace, self.party_id)
        missing_folder = Path(self.folder.name) / "no-such-folder" / "invoice.pdf"
        self.assertIsNone(history.do_print_document("INV-0001", missing_folder))
        self.assertIn("Not printed", history.print_notice.text())

    def test_page_print_methods_write_files(self):
        self.page.doc_date.setText("2026-01-05")
        self.page.doc_amount.setText("100.00")
        self.page.create_document()
        self.page.table.selectRow(0)
        self.page.open_history()
        history = self.win.tabs.currentWidget()
        self.assertIsInstance(history, HistoryPage)
        history.documents.selectRow(0)
        target = Path(self.folder.name) / "from-history.pdf"
        self.assertEqual(history.do_print_document(history._history_docs[0]["id"], target), target)
        self.assertTrue(target.read_bytes().startswith(b"%PDF"))


if __name__ == "__main__":
    unittest.main()
