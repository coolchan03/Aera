import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera.ui.attachments_page import AttachmentsPage, NOT_STORED, STATUS
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])


class AttachmentsPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def test_status_says_attachments_cannot_be_saved_yet(self):
        self.win.open_page("attachments")
        page = self.win.tabs.currentWidget()
        self.assertIsInstance(page, AttachmentsPage)
        self.assertEqual(page.status.text(), STATUS)
        self.assertIn("cannot be saved yet", page.status.text())

    def test_demo_transactions_are_listed_as_not_stored_and_labelled_demo(self):
        self.win.load_demo_company()
        self.win.open_page("attachments")
        page = self.win.tabs.currentWidget()
        self.assertTrue(page.status.text().startswith("[DEMO]"))
        self.assertGreater(page.table.rowCount(), 0)
        for row in range(page.table.rowCount()):
            self.assertEqual(page.table.item(row, 3).text(), NOT_STORED)


if __name__ == "__main__":
    unittest.main()
