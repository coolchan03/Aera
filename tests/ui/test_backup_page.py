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
        self.folder = tempfile.TemporaryDirectory()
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

    def test_backup_settings_save_and_rotation_keeps_the_newest(self):
        from aera.ui.settings import load_settings
        external = self.root / "external-drive"
        external.mkdir()
        self.win.load_demo_company()
        self.win.open_page("backup")
        page = self.win.tabs.currentWidget()
        backup_dir = self.root / "rotation"
        backup_dir.mkdir()
        page.auto_backup.setChecked(True)
        page.backup_keep.setValue(2)
        page.backup_folder.setText(str(backup_dir))
        page.save_backup_settings()
        self.assertIn("Backup settings saved", page.notice.text())
        saved = load_settings(self.root / "config")
        self.assertEqual((saved.auto_backup, saved.backup_keep, saved.backup_folder),
                         (True, 2, str(backup_dir)))
        for _ in range(3):
            page.create_backup()
        self.assertEqual(page.table.rowCount(), 2)
        self.assertIn("Old backups removed by rotation: 1", page.notice.text())
        self.assertEqual(len(list(backup_dir.iterdir())), 2)

    def test_missing_backup_folder_is_refused(self):
        self.win.open_page("backup")
        page = self.win.tabs.currentWidget()
        page.backup_folder.setText(str(self.root / "missing"))
        self.assertFalse(page.save_backup_settings())
        self.assertIn("does not exist", page.notice.text())

    def test_enabled_auto_backup_runs_when_a_real_company_opens(self):
        from aera.company import CompanyService
        from aera.ui.demo import DemoEngine
        from aera.ui.settings import Settings, save_settings
        backup_dir = self.root / "auto"
        backup_dir.mkdir()
        save_settings(self.root / "config", Settings(auto_backup=True, backup_keep=1,
                                                      backup_folder=str(backup_dir)))
        company = self.root / "real" / "Synthetic.aera"
        company.parent.mkdir()
        CompanyService(DemoEngine()).create(company, name="Synthetic auto backup")
        window = MainWindow(self.root / "config", engine=DemoEngine())
        self.addCleanup(window.close)
        window.open_company_path(company)
        backups = list(backup_dir.iterdir())
        self.assertEqual(len(backups), 1)
        self.assertIn("Automatic backup created and verified", window.statusBar().currentMessage())


if __name__ == "__main__":
    unittest.main()
