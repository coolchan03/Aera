import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import (QAbstractButton, QApplication, QComboBox, QDateEdit, QLabel, QLineEdit,
                               QListWidget, QTableWidget, QTextEdit)

from aera.ui import sample_company
from aera.ui.shell import NAV, MainWindow
from tests.test_chart_accounts_controlled import ControlledLedgerEngine

APP = QApplication.instance() or QApplication([])


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.config = Path(folder.name) / "config"
        self.window = MainWindow(self.config, engine=ControlledLedgerEngine())
        self.addCleanup(self.window.close)
        self.window.workspace = sample_company.create(Path(folder.name) / "T.aera", ControlledLedgerEngine())

    def tab_keys(self):
        tabs = self.window.tabs
        return [tabs.widget(i).objectName() for i in range(tabs.count())]


class WorkspaceTests(Base):
    def test_a_saved_workspace_reopens_its_screens_after_restart(self):
        for key in ("reports", "payroll", "inventory"):
            self.window.open_page(key)
        self.window.open_page("payroll")
        self.window.save_workspace("Month end")
        again = MainWindow(self.config, engine=ControlledLedgerEngine())
        self.addCleanup(again.close)
        again.workspace = self.window.workspace
        again.apply_workspace("Month end")
        keys = [again.tabs.widget(i).objectName() for i in range(again.tabs.count())]
        self.assertEqual(keys, ["company", "reports", "payroll", "inventory"])
        self.assertEqual(again.tabs.currentWidget().objectName(), "payroll")

    def test_saving_again_replaces_and_a_missing_or_bad_name_is_reported(self):
        self.window.save_workspace("A")
        self.window.open_page("reports")
        self.window.save_workspace("A")
        self.assertEqual(self.window.workspace_names(), ["A"])
        self.window.save_workspace("bad|name")
        self.assertEqual(self.window.workspace_names(), ["A"])
        self.window.apply_workspace("nope")
        self.assertIn("nope", self.window.statusBar().currentMessage())


class AccessibilityTests(Base):
    """Every control a person types in or chooses from has a name a screen reader can announce."""

    def test_every_screen_names_its_controls(self):
        missing = []
        for _label, key, _text in NAV:
            self.window.open_page(key)
            page = self.window.tabs.currentWidget()
            buddies = {label.buddy() for label in page.findChildren(QLabel) if label.buddy()}
            kinds = (QLineEdit, QComboBox, QDateEdit, QTableWidget, QTextEdit, QListWidget)
            for widget in [w for kind in kinds for w in page.findChildren(kind)]:
                inner = isinstance(widget, QLineEdit) and widget.objectName() == "qt_spinbox_lineedit"
                combo_edit = isinstance(widget, QLineEdit) and isinstance(widget.parent(), QComboBox)
                if inner or combo_edit:
                    continue
                if not widget.accessibleName() and widget not in buddies:
                    missing.append(f"{key}: {type(widget).__name__}")
            for button in page.findChildren(QAbstractButton):
                if button.metaObject().className() == "QPushButton" and not (button.text() or button.accessibleName()):
                    missing.append(f"{key}: unnamed button")
        self.assertEqual(missing, [])
