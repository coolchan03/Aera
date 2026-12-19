import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PySide6.QtWidgets import QApplication, QFileDialog

from aera import report_footnotes
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.reports_page import FootnotesDialog, ReportsPage
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])


class ReportFootnotesPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)
        self.demo = services.load_demo(Path(self.folder.name) / "demo")
        self.win._open(self.demo)
        self.page = ReportsPage(self.win)

    def test_default_footnote_is_shown_on_the_page(self):
        self.assertEqual(self.page.notes, ["These reports have not been audited."])
        self.assertIn("These reports have not been audited.", self.page.footnotes_label.text())

    def test_save_footnotes_updates_the_label_and_the_company(self):
        saved = self.page.do_save_footnotes("These reports have not been audited.\nPrepared in house.")
        self.assertEqual(saved, ["These reports have not been audited.", "Prepared in house."])
        self.assertIn("Prepared in house.", self.page.footnotes_label.text())
        self.assertEqual(report_footnotes.load_notes(CompanyStore(self.demo.path)), saved)

    def test_bad_footnote_is_refused_with_a_message(self):
        self.assertIsNone(self.page.do_save_footnotes("x" * 301))
        self.assertIn("Footnotes not saved", self.page.notice.text())
        self.assertEqual(report_footnotes.load_notes(CompanyStore(self.demo.path)),
                         ["These reports have not been audited."])

    def test_clearing_lines_shows_no_footnotes(self):
        self.assertEqual(self.page.do_save_footnotes(""), [])
        self.assertEqual(self.page.footnotes_label.text(), "Footnotes: none.")

    def test_reset_returns_to_the_default_note(self):
        self.page.do_save_footnotes("Own note")
        self.assertEqual(self.page.do_reset_footnotes(), ["These reports have not been audited."])
        self.assertIn("These reports have not been audited.", self.page.footnotes_label.text())

    def test_exported_csv_contains_the_saved_footnote(self):
        self.page.do_save_footnotes("These reports have not been audited.")
        self.page.run()
        self.assertTrue(self.page._result.exportable)
        target = Path(self.folder.name) / "report.csv"
        with mock.patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")):
            self.page.export("csv")
        text = target.read_text(encoding="utf-8")
        self.assertIn("Footnote: These reports have not been audited.", text)

    def test_dialog_starts_with_one_line_per_note(self):
        dialog = FootnotesDialog(["First.", "Second."], self.page)
        self.assertEqual(dialog.edit.toPlainText(), "First.\nSecond.")

    def test_no_company_refuses_a_save(self):
        self.win.workspace = None
        self.assertIsNone(self.page.do_save_footnotes("Some note"))
        self.assertIn("No company is open", self.page.notice.text())


if __name__ == "__main__":
    unittest.main()
