import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import io
import tempfile
import unittest
from pathlib import Path

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import QApplication

from uuid import NAMESPACE_URL, uuid5

from aera import report_designer as rd
from aera.company import CompanyService
from aera.models import PostingCommand, SplitInput
from aera.postings import post_and_record
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.demo import DEMO_POSTINGS, DemoEngine
from aera.ui.report_designer_page import ReportDesignerPage
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])


class ReportDesignerPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)
        self.ws = services.load_demo(self.folder.name)
        self.path = self.ws.path
        self.store = CompanyStore(self.path)

    def _open(self):
        self.win._open(self.ws)
        page = ReportDesignerPage(self.win)
        page.start.setDate(QDate(2026, 1, 1))
        page.end.setDate(QDate(2026, 12, 31))
        return page

    def test_no_company_messages(self):
        page = ReportDesignerPage(self.win)
        self.assertIn("No company is open", page.notice.text())
        self.assertIsNone(page.do_save())
        self.assertIsNone(page.do_run())
        self.assertFalse(page.do_export("csv", Path(self.folder.name) / "x.csv"))

    def test_load_rows_save_run_export_and_reload(self):
        page = self._open()
        rows = page.do_load_rows()
        self.assertGreaterEqual(len(rows), 1)
        labels = [page.accounts.item(i).data(Qt.UserRole) for i in range(page.accounts.count())]
        self.assertIn("DEMO income (synthetic)", labels)
        # Tick the income row and add a formula row.
        for i in range(page.accounts.count()):
            item = page.accounts.item(i)
            if item.data(Qt.UserRole) == "DEMO income (synthetic)":
                item.setCheckState(Qt.Checked)
        page.name.setText("Income doubled")
        page.kind.setCurrentIndex(page.kind.findData("profit_and_loss"))
        page.do_add_formula("Double income", "DEMO_income__synthetic * 2")
        saved = page.do_save()
        self.assertIsNotNone(saved)
        self.assertEqual(saved.version, 1)
        self.assertIn("Saved Income doubled (v1)", page.notice.text())
        self.assertEqual(page.saved.count(), 1)
        result = page.do_run()
        self.assertIsNotNone(result)
        table_rows = [[page.table.item(r, c).text() for c in range(page.table.columnCount())]
                      for r in range(page.table.rowCount())]
        self.assertEqual(table_rows, [["DEMO income (synthetic)", "165.25"],
                                      ["Double income", "330.50"]])
        csv_path = Path(self.folder.name) / "custom.csv"
        self.assertTrue(page.do_export("csv", csv_path))
        text = csv_path.read_text(encoding="utf-8")
        self.assertIn("Double income,330.50", text)
        self.assertIn("These reports have not been audited.", text)
        pdf_path = Path(self.folder.name) / "custom.pdf"
        self.assertTrue(page.do_export("pdf", pdf_path))
        data = pdf_path.read_bytes()
        self.assertTrue(data.startswith(b"%PDF-"))
        from pypdf import PdfReader
        pdf_text = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(data)).pages)
        self.assertIn("Income doubled", pdf_text)
        self.assertIn("330.50", pdf_text)

        # A fresh page loads the saved design and keeps its rows and formula.
        page2 = ReportDesignerPage(self.win)
        page2.start.setDate(QDate(2026, 1, 1))
        page2.end.setDate(QDate(2026, 12, 31))
        self.assertEqual(page2.saved.currentText(), "Income doubled (v1)")
        loaded = page2.do_load_selected()
        self.assertIsNotNone(loaded)
        self.assertEqual(page2.name.text(), "Income doubled")
        self.assertEqual(page2.formulas.rowCount(), 1)
        self.assertEqual(page2.formulas.item(0, 1).text(), "DEMO_income__synthetic * 2")
        checked = page2._checked_accounts()
        self.assertEqual(checked, ["DEMO income (synthetic)"])
        # Saving unchanged content keeps version 1; changing the formula makes version 2.
        self.assertEqual(page2.do_save().version, 1)
        page2.formulas.setItem(0, 1, page2.formulas.item(0, 1).clone())
        page2.formulas.item(0, 1).setText("DEMO_income__synthetic * 3")
        changed = page2.do_save()
        self.assertEqual(changed.version, 2)
        self.assertEqual(rd.load_store(self.store).history(saved.definition_id)[-1].version, 2)

    def test_bad_formula_and_bad_kind_save_nothing_and_run_reports_reason(self):
        page = self._open()
        page.do_load_rows()
        page.name.setText("Broken")
        page.do_add_formula("Bad", "missing_row + 1")
        self.assertIsNone(page.do_save())
        self.assertIn("Report not saved", page.notice.text())
        self.assertEqual(page.saved.count(), 0)
        result = page.do_run()
        self.assertIsNone(result)
        self.assertIn("Report not run", page.notice.text())
        self.assertFalse(page.csv_button.isEnabled())

    def test_template_rows_come_from_hidden_zero_filtered_base_report(self):
        page = self._open()
        page.kind.setCurrentIndex(page.kind.findData("trial_balance"))
        rows = page.do_load_rows()
        self.assertEqual(len(rows), 2)  # bank and income in the synthetic demo postings
        labels = [r[1] for r in rows]
        self.assertIn("DEMO bank (synthetic)", labels)


if __name__ == "__main__":
    unittest.main()
