import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QInputDialog

from aera.company import CompanyService
from aera.ui.demo import DemoEngine
from aera.ui.dialogs import CompanySwitcher
from aera.ui.settings import RECENT_LIMIT, Settings, load_settings, with_recent_company
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])


def _make_company(folder, name):
    path = Path(folder) / f"{name}.aera"
    CompanyService(DemoEngine()).create(path, name=name)
    return path


class OpenNewSwitchTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config", engine=DemoEngine())
        self.addCleanup(self.win.close)

    def test_open_uses_file_dialog_and_opens_the_real_company(self):
        path = _make_company(self.folder.name, "Synthetic Open")
        with mock.patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")) as dialog:
            self.win.open_company_requested()
        dialog.assert_called_once()
        self.assertEqual(self.win.workspace.path, path)
        self.assertFalse(self.win.workspace.demo)
        self.assertNotIn("[DEMO]", self.win.windowTitle())

    def test_cancelled_open_changes_nothing(self):
        with mock.patch.object(QFileDialog, "getOpenFileName", return_value=("", "")):
            self.win.open_company_requested()
        self.assertIsNone(self.win.workspace)

    def test_open_of_a_damaged_file_reports_and_keeps_current_company(self):
        bad = Path(self.folder.name) / "damaged.aera"
        bad.write_bytes(b"not a company")
        with mock.patch.object(QFileDialog, "getOpenFileName", return_value=(str(bad), "")):
            self.win.open_company_requested()
        self.assertIsNone(self.win.workspace)
        self.assertIn("Could not open damaged.aera", self.win.statusBar().currentMessage())

    def test_new_company_creates_through_create_path_and_opens_it(self):
        target = Path(self.folder.name) / "New Synthetic"
        with mock.patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")), \
                mock.patch.object(QInputDialog, "getText", return_value=("New Synthetic Ltd", True)):
            self.win.new_company_requested()
        created = Path(str(target) + ".aera")
        self.assertTrue(created.exists())
        self.assertEqual(self.win.workspace.name, "New Synthetic Ltd")
        self.assertFalse(self.win.workspace.demo)

    def test_new_company_without_engine_is_refused_before_any_dialog(self):
        win = MainWindow(Path(self.folder.name) / "config2")
        self.addCleanup(win.close)
        with mock.patch.object(QFileDialog, "getSaveFileName") as dialog:
            win.new_company_requested()
        dialog.assert_not_called()
        self.assertIsNone(win.workspace)
        self.assertIn("AERA_GNUCASH_PYTHON", win.statusBar().currentMessage())

    def test_new_company_never_overwrites_an_existing_file(self):
        existing = _make_company(self.folder.name, "Already Here")
        with mock.patch.object(QFileDialog, "getSaveFileName", return_value=(str(existing), "")), \
                mock.patch.object(QInputDialog, "getText") as name_prompt:
            self.win.new_company_requested()
        name_prompt.assert_not_called()
        self.assertIsNone(self.win.workspace)
        self.assertIn("already exists", self.win.statusBar().currentMessage())

    def test_opened_company_is_added_to_recent_list_saved_outside_company_file(self):
        path = _make_company(self.folder.name, "Recent One")
        self.win.open_company_path(path)
        saved = load_settings(Path(self.folder.name) / "config")
        self.assertEqual(saved.recent_companies, (str(path),))
        self.assertFalse((path.parent / "settings.json").exists())

    def test_demo_is_never_added_to_recent_list(self):
        self.win.load_demo_company()
        self.assertEqual(load_settings(Path(self.folder.name) / "config").recent_companies, ())


class SwitcherTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.config = Path(self.folder.name) / "config"
        self.win = MainWindow(self.config, engine=DemoEngine())
        self.addCleanup(self.win.close)

    def test_switcher_lists_only_recent_files_that_still_exist(self):
        first = _make_company(self.folder.name, "First")
        second = _make_company(self.folder.name, "Second")
        gone = Path(self.folder.name) / "gone.aera"
        self.win.settings = Settings(recent_companies=(str(second), str(gone), str(first)))
        dialog = CompanySwitcher([p for p in self.win.settings.recent_companies if Path(p).is_file()],
                                 self.folder.name)
        self.addCleanup(dialog.close)
        listed = [dialog.list.item(i).text() for i in range(dialog.list.count())]
        self.assertEqual(listed, [str(second), str(first)])

    def test_switch_opens_the_chosen_recent_company(self):
        first = _make_company(self.folder.name, "First")
        second = _make_company(self.folder.name, "Second")
        self.win.open_company_path(first)
        self.win.open_company_path(second)
        self.win.workspace = None

        def choose_first(dialog):
            dialog.list.setCurrentRow(1)  # the list is ordered most recent first
            dialog.open_selected()
            return QDialog.Accepted

        with mock.patch.object(CompanySwitcher, "exec", choose_first):
            self.win.switch_company_requested()
        self.assertEqual(self.win.workspace.path, first)

    def test_switch_with_no_recent_companies_offers_browse_only(self):
        dialog = CompanySwitcher([], self.folder.name)
        self.addCleanup(dialog.close)
        dialog.open_selected()
        self.assertIsNone(dialog.selected_path)
        self.assertFalse(dialog.open_button.isEnabled())
        self.assertTrue(dialog.browse_button.isEnabled())

    def test_browse_in_switcher_returns_a_chosen_file(self):
        path = _make_company(self.folder.name, "Browsed")
        dialog = CompanySwitcher([], self.folder.name)
        self.addCleanup(dialog.close)
        with mock.patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")):
            dialog.browse()
        self.assertEqual(dialog.selected_path, str(path))


class RecentListTests(unittest.TestCase):
    def test_most_recent_first_no_duplicates_and_capped(self):
        settings = Settings()
        for index in range(RECENT_LIMIT + 3):
            settings = with_recent_company(settings, f"/synthetic/company-{index}.aera")
        settings = with_recent_company(settings, "/synthetic/company-5.aera")
        self.assertEqual(len(settings.recent_companies), RECENT_LIMIT)
        self.assertEqual(settings.recent_companies[0], "/synthetic/company-5.aera")
        self.assertEqual(len(set(settings.recent_companies)), RECENT_LIMIT)


if __name__ == "__main__":
    unittest.main()


class NewCompanyPasswordTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.win = MainWindow(self.folder / "config", engine=DemoEngine())
        self.addCleanup(self.win.close)

    def create(self, *answers):
        from aera import encryption
        target = self.folder / "Secret.aera"
        with mock.patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")), \
                mock.patch.object(QInputDialog, "getText", side_effect=[(a, True) for a in answers]):
            self.win.new_company_requested()
        return target.exists() and encryption.is_encrypted(target), target

    def test_a_password_encrypts_the_new_company(self):
        self.assertTrue(self.create("Secret", "long enough pw", "long enough pw")[0])

    def test_blank_password_is_an_explicit_choice(self):
        encrypted, target = self.create("Secret", "")
        self.assertTrue(target.exists())
        self.assertFalse(encrypted)

    def test_mismatched_passwords_create_nothing(self):
        self.assertFalse(self.create("Secret", "long enough pw", "typo")[1].exists())
        self.assertIn("did not match", self.win.statusBar().currentMessage())
