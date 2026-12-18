import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PySide6.QtWidgets import QApplication, QLabel

from aera.ui.backup_page import BackupPage, NO_COMPANY
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])
DIALOG = "aera.ui.backup_page.QFileDialog.getSaveFileName"


class BackupPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.win = MainWindow(self.root / "config")
        self.addCleanup(self.win.close)

    def test_no_company_says_so_and_cannot_back_up(self):
        self.win.open_page("backup")
        page = self.win.tabs.currentWidget()
        self.assertIsInstance(page, BackupPage)
        self.assertIn(NO_COMPANY, page.status.text())
        self.assertFalse(page.backup_button.isEnabled())

    def test_backup_is_listed_verified_and_restores_only_to_a_new_file(self):
        self.win.load_demo_company()
        self.win.open_page("backup")
        page = self.win.tabs.currentWidget()
        self.assertIn("[DEMO]", page.status.text())
        page.create_backup()
        self.assertIn("created and verified", page.notice.text())
        self.assertEqual(page.table.rowCount(), 1)
        self.assertEqual(page.table.item(0, 1).text(), "yes")

        page.table.selectRow(0)
        target = self.root / "restored.aera"
        with mock.patch(DIALOG, return_value=(str(target), "")):
            page.restore_selected()
        self.assertTrue(target.is_file())
        self.assertIn("Restored to a new file", page.notice.text())

        # restoring onto an existing file is refused and the file is left as it was
        before = target.read_bytes()
        with mock.patch(DIALOG, return_value=(str(target), "")):
            page.restore_selected()
        self.assertIn("Not restored", page.notice.text())
        self.assertEqual(target.read_bytes(), before)

    def test_restore_needs_a_selected_backup(self):
        self.win.open_page("backup")
        page = self.win.tabs.currentWidget()
        page.restore_selected()
        self.assertIn("Select a backup", page.notice.text())


if __name__ == "__main__":
    unittest.main()
