import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel

from aera.ui.settings import load_settings
from aera.ui.shell import MainWindow, NAV, NAV_GROUPS, MENUS, VERSION_SCOPE_NOTICE, NotBuiltPage
from unittest import mock

APP = QApplication.instance() or QApplication([])


class ShellTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name))
        self.addCleanup(self.win.close)

    def test_required_menus_exist(self):
        titles = [self.win.menus[name].title() for name in MENUS]
        self.assertEqual(len(titles), 12)
        for name in MENUS:
            self.assertTrue(self.win.menus[name].actions(), f"{name} is empty")

    def test_every_screen_is_in_a_menu_and_opens_from_it(self):
        labels = {label for label, _key, _m in NAV}
        listed = {a.text() for m in self.win.menus.values() for a in m.actions()} | {"Find"}
        self.assertEqual(labels - listed, set())
        next(a for a in self.win.menus["Vendors"].actions() if a.text() == "Pay bills").trigger()
        self.assertEqual(self.win.tabs.currentWidget().objectName(), "paybills")

    def test_shortcuts_are_used_once_each(self):
        keys = [a.shortcut().toString() for m in self.win.menus.values() for a in m.actions()
                if a.shortcut().toString()]
        self.assertEqual(len(keys), len(set(keys)), keys)
        self.assertTrue({"Ctrl+I", "Ctrl+W", "Ctrl+R", "Ctrl+J", "Ctrl+F"} <= set(keys))

    def test_window_menu_lists_open_screens(self):
        self.win.open_page("reports")
        self.win.open_page("parties")
        menu = self.win.menus["Window"]
        for _again in range(2):
            menu.aboutToShow.emit()
        names = [a.text() for a in menu.actions()][[a.text() for a in menu.actions()].index("Open screens") + 1:]
        self.assertEqual(names, ["Company", "Reports", "Customers and vendors"])
        menu.actions()[-2].trigger()
        self.assertEqual(self.win.tabs.currentWidget().objectName(), "reports")
        self.win.close_current()
        self.assertEqual(self.win.tabs.count(), 2)

    def test_navigation_lists_every_area(self):
        items = [self.win.nav.item(i) for i in range(self.win.nav.count())]
        areas = [(i.text(), i.data(Qt.UserRole)) for i in items if i.data(Qt.UserRole)]
        self.assertEqual(sorted(areas), sorted((label, key) for label, key, _ in NAV))
        headings = [i.text() for i in items if not i.data(Qt.UserRole)]
        self.assertEqual(headings, [title for title, _keys in NAV_GROUPS])

    def test_navigation_opens_by_keyboard_and_follows_the_screen_in_front(self):
        self.win.open_page("reports")
        self.assertEqual(self.win.nav.currentItem().data(Qt.UserRole), "reports")
        self.win.show()
        self.win.activateWindow()
        self.win.nav.setFocus()
        QTest.keyClick(self.win.nav, Qt.Key_Down)
        QTest.keyClick(self.win.nav, Qt.Key_Return)
        self.assertEqual(self.win.tabs.currentWidget().objectName(), "budgets")

    def test_unbuilt_pages_say_not_built_and_show_no_numbers(self):
        page = NotBuiltPage("Sample", "a missing module")
        texts = [label.text() for label in page.findChildren(QLabel)]
        self.assertTrue(any("Not built yet" in t for t in texts))
        self.assertFalse(any(ch.isdigit() for t in texts if "Not built yet" in t for ch in t.split("Missing")[0]))

    def test_navigation_click_reuses_existing_tab(self):
        self.win.open_page("reports")
        count = self.win.tabs.count()
        self.win.open_page("reports")
        self.assertEqual(self.win.tabs.count(), count)

    def test_company_page_states_the_encryption_and_role_scope(self):
        self.win.open_page("company")
        notice = self.win.pages["company"].scope
        self.assertEqual(notice.text(), VERSION_SCOPE_NOTICE)
        self.assertIn("encryption", notice.text())
        self.assertIn("user roles", notice.text())
        self.assertIn("Multi-user access", notice.text())

    def test_scope_notice_is_visible_with_a_demo_company_open(self):
        self.win.load_demo_company()
        self.win.open_page("company")
        self.assertIn("Multi-user access", self.win.pages["company"].scope.text())

    def test_help_menu_shows_the_deferral_notice(self):
        titles = [a.text() for a in self.win.menus["Help"].actions()]
        self.assertIn("What is not in this version", titles)
        action = next(a for a in self.win.menus["Help"].actions() if a.text() == "What is not in this version")
        with mock.patch("aera.ui.shell.QMessageBox.information") as shown:
            action.trigger()
        shown.assert_called_once()
        self.assertEqual(shown.call_args.args[2], VERSION_SCOPE_NOTICE)

    def test_demo_is_labelled_in_title_and_status_bar(self):
        self.win.load_demo_company()
        self.assertIn("[DEMO]", self.win.windowTitle())
        self.assertIn("[DEMO]", self.win._status.text())
        self.assertIn("DEMO-Synthetic-v2.aera", self.win._status.text())

    def test_company_page_shows_real_summary_after_demo_load(self):
        self.win.load_demo_company()
        self.win.open_page("company")
        page = self.win.pages["company"]
        self.assertIn("Revision: 2", page.body.text())
        self.assertIn("DEMO data", page.body.text())

    def test_close_company_clears_status(self):
        self.win.load_demo_company()
        self.win.close_company()
        self.assertEqual(self.win.windowTitle(), "Aera")

    def test_theme_and_accent_persist_outside_the_company_file(self):
        self.win.set_theme("dark")
        self.win.set_accent("#aa3300")
        saved = load_settings(self.folder.name)
        self.assertEqual((saved.theme, saved.accent), ("dark", "#aa3300"))
        self.assertFalse(any(Path(self.folder.name).rglob("*.aera")))

    def test_navigation_toggle_is_saved(self):
        self.win.toggle_navigation()
        self.assertFalse(load_settings(self.folder.name).nav_visible)
        self.assertTrue(self.win.nav.isHidden())

    def test_new_company_without_engine_is_refused_and_creates_nothing(self):
        self.win.new_company_requested()
        self.assertEqual(list(Path(self.folder.name).rglob("*.aera")), [])
        self.assertIsNone(self.win.workspace)
