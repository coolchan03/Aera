import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication, QLabel

from aera.ui.shell import MainWindow
from aera.ui.taxes_page import BANNER, TaxesPage

APP = QApplication.instance() or QApplication([])


def _all_text(page):
    return "\n".join(label.text() for label in page.findChildren(QLabel))


class TaxesPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)
        self.win.open_page("taxes")
        self.page = self.win.tabs.currentWidget()

    def test_page_is_labelled_estimate_not_for_filing_with_sign_convention(self):
        self.assertIsInstance(self.page, TaxesPage)
        text = _all_text(self.page)
        self.assertIn("ESTIMATE, NOT FOR FILING", BANNER)
        self.assertIn("ESTIMATE, NOT FOR FILING", text)
        self.assertIn("positive employer tax cost", text)
        self.assertEqual(self.page.table.rowCount(), 0)

    def test_estimate_lists_each_employer_line_from_the_draft_table(self):
        self.page.wages.setText("50000, 200000")
        self.page.estimate()
        labels = [self.page.table.item(r, 0).text() for r in range(self.page.table.rowCount())]
        self.assertEqual(len(labels), 3)
        self.assertTrue(all(label.startswith("estimate, not for filing") for label in labels))
        self.assertIn("draft, not verified for filing", self.page.notice.text())

    def test_bad_wage_is_refused_with_the_reason(self):
        self.page.wages.setText("fifty thousand")
        self.page.estimate()
        self.assertIn("not a number", self.page.notice.text())
        self.assertEqual(self.page.table.rowCount(), 0)

    def test_year_without_a_draft_table_gives_no_estimate(self):
        self.page.year.setText("1999")
        self.page.wages.setText("1000")
        self.page.estimate()
        self.assertIn("No estimate", self.page.notice.text())
        self.assertEqual(self.page.table.rowCount(), 0)


if __name__ == "__main__":
    unittest.main()
