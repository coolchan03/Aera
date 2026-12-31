import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication, QFileDialog

from aera.ui.demo import DemoEngine
from aera.ui.settings import Settings, load_settings, save_settings
from aera.ui.settings_page import SettingsPage
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])


class SettingsPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.config = Path(self.folder.name) / "config"
        self.win = MainWindow(self.config, engine=DemoEngine())
        self.addCleanup(self.win.close)
        self.win.open_settings_page()
        self.page = self.win.tabs.currentWidget()
        self.assertIsInstance(self.page, SettingsPage)

    def test_theme_choices_are_system_light_and_dark(self):
        labels = [self.page.theme.itemText(i) for i in range(self.page.theme.count())]
        self.assertEqual(labels, ["System", "Light", "Dark"])
        self.assertEqual(Settings().theme, "system")

    def test_theme_accent_and_folder_are_saved_in_the_config_folder(self):
        self.page.theme.setCurrentText("Dark")
        self.page._accent = "#aa3300"
        self.page.folder.setText(self.folder.name)
        self.page.save()
        saved = load_settings(self.config)
        self.assertEqual((saved.theme, saved.accent, saved.default_folder), ("dark", "#aa3300", self.folder.name))
        self.assertEqual(list(Path(self.folder.name).rglob("*.aera")), [])

    def test_saved_theme_is_applied_to_the_window(self):
        self.page.theme.setCurrentText("Dark")
        self.page.save()
        self.assertEqual(self.win.palette().color(QPalette.Window).name(), "#0b1220")

    def test_invalid_accent_is_refused_and_nothing_changes(self):
        before = load_settings(self.config)
        self.page._accent = "red"
        self.page.save()
        self.assertIn("accent", self.page.notice.text())
        self.assertEqual(load_settings(self.config), before)

    def test_missing_default_folder_is_refused(self):
        self.page.folder.setText(str(Path(self.folder.name) / "no-such-folder"))
        self.page.save()
        self.assertIn("does not exist", self.page.notice.text())
        self.assertEqual(load_settings(self.config).default_folder, "")

    def test_default_folder_becomes_the_start_folder_for_dialogs(self):
        self.page.folder.setText(self.folder.name)
        self.page.save()
        self.assertEqual(self.win._start_dir(), self.folder.name)

    def test_clear_recent_list_is_saved(self):
        save_settings(self.config, Settings(recent_companies=("/synthetic/a.aera", "/synthetic/b.aera")))
        self.win.open_settings_page()
        page = self.win.tabs.currentWidget()
        page.clear_recent()
        page.save()
        self.assertEqual(load_settings(self.config).recent_companies, ())

    def test_choose_folder_fills_the_field(self):
        with mock.patch.object(QFileDialog, "getExistingDirectory", return_value=self.folder.name):
            self.page.choose_folder()
        self.assertEqual(self.page.folder.text(), self.folder.name)

    def test_settings_page_is_not_repeated_when_reopened(self):
        self.win.open_settings_page()
        names = [self.win.tabs.tabText(i) for i in range(self.win.tabs.count())]
        self.assertEqual(names.count("Settings"), 1)

    def test_default_folder_must_be_a_string_in_the_model(self):
        from aera.ui.settings import SettingsError
        with self.assertRaises(SettingsError):
            Settings(default_folder=5)

    def test_settings_are_grouped_filtered_and_show_the_security_state(self):
        self.assertEqual(self.page.appearance_box.title(), "Appearance (this computer)")
        self.assertEqual(self.page.files_box.title(), "Files and folders (this computer)")
        self.assertEqual(self.page.security_box.title(), "Company, security and access (company file)")
        self.assertIn("No company is open", self.page.security_state.text())
        self.assertIn("1.0.0-pre34", self.page.about.text())
        self.page.filter.setText("encryption")
        self.assertTrue(self.page.appearance_box.isHidden())
        self.assertFalse(self.page.security_box.isHidden())
        self.page.filter.setText("theme")
        self.assertFalse(self.page.appearance_box.isHidden())
        self.assertTrue(self.page.files_box.isHidden())
        self.page.filter.setText("")
        self.win.load_demo_company()
        self.page.refresh()
        self.assertIn("Plaintext on disk", self.page.security_state.text())


if __name__ == "__main__":
    unittest.main()
