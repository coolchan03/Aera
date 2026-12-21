import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QTableWidget, QTreeWidget

from aera.ui.demo import DemoEngine
from aera.ui.shell import AccountsPage, MainWindow

APP = QApplication.instance() or QApplication([])


def _leaves(tree):
    out = []
    for i in range(tree.topLevelItemCount()):
        group = tree.topLevelItem(i)
        for j in range(group.childCount()):
            out.append(group.child(j).data(0, Qt.UserRole))
    return out


class AccountsPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name))
        self.addCleanup(self.win.close)
        self.win.load_demo_company()
        self.win.open_page("accounts")
        self.page = self.win.tabs.currentWidget()
        self.assertIsInstance(self.page, AccountsPage)

    def test_tree_groups_demo_accounts_by_type(self):
        tree = self.page.tree
        self.assertIsInstance(tree, QTreeWidget)
        self.assertEqual(tree.topLevelItemCount(), 2)  # ASSET and INCOME groups
        self.assertEqual(sorted(_leaves(tree)), sorted([DemoEngine.BANK, DemoEngine.INCOME]))

    def test_filter_narrows_the_tree(self):
        self.page.filter.setText("income")
        self.assertEqual(_leaves(self.page.tree), [DemoEngine.INCOME])
        self.page.filter.setText("")
        self.assertEqual(len(_leaves(self.page.tree)), 2)

    def test_double_click_opens_history_from_saved_postings(self):
        tree = self.page.tree
        for i in range(tree.topLevelItemCount()):
            group = tree.topLevelItem(i)
            for j in range(group.childCount()):
                if group.child(j).data(0, Qt.UserRole) == DemoEngine.BANK:
                    tree.itemDoubleClicked.emit(group.child(j), 0)
        history = self.win.tabs.currentWidget()
        table = history.findChild(QTableWidget)
        self.assertIsNotNone(table)
        self.assertEqual(table.rowCount(), 2)  # two synthetic receipts
        self.assertEqual(table.item(1, 3).text(), "165.25")

    def test_create_and_edit_refused_with_message(self):
        self.page.create_button.click()
        self.assertIn("not available", self.page.notice.text())
        self.page.edit_button.click()
        self.assertIn("not available", self.page.notice.text())
        self.page.delete_button.click()
        self.assertIn("not available", self.page.notice.text())
        self.page.import_button.click()
        self.assertIn("not available", self.page.notice.text())


if __name__ == "__main__":
    unittest.main()
