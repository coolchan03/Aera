import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera import account_view
from aera.company import CompanyService
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.demo import DemoEngine
from aera.ui.shell import AccountsPage, MainWindow

APP = QApplication.instance() or QApplication([])


class AccountChangeTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def test_service_refuses_create_and_edit_without_writing(self):
        path = Path(self.folder.name) / "Synthetic.aera"
        CompanyService(DemoEngine()).create(path, name="Synthetic")
        before = path.read_bytes()
        ws = services.open_company(path, None)
        for action in ("create", "edit", "delete"):
            with self.assertRaises(account_view.AccountChangeRefused) as raised:
                services.change_account(ws, action)
            self.assertIn("no native engine is configured", str(raised.exception))
        self.assertEqual(path.read_bytes(), before)

    def test_service_refuses_when_no_company_is_open(self):
        with self.assertRaises(account_view.AccountChangeRefused) as raised:
            services.change_account(None, "create")
        self.assertIn("no company is open", str(raised.exception))

    def test_buttons_show_the_refusal_and_change_nothing(self):
        self.win.open_page("accounts")
        page = self.win.tabs.currentWidget()
        self.assertIsInstance(page, AccountsPage)
        page.create_button.click()
        self.assertIn("not available", page.notice.text())
        page.edit_button.click()
        self.assertIn("edit", page.notice.text())
        page.delete_button.click()
        self.assertIn("not available", page.notice.text())
        self.assertIsNone(self.win.workspace)

    def test_dialog_offers_chart_parents_and_returns_create_values(self):
        from aera.ui.shell import AccountDialog
        chart = {"root_id": "c" * 32, "accounts": [
            {"account_id": "1" * 32, "name": "Assets", "code": "1000", "account_type": "ASSET",
             "parent_id": "c" * 32, "placeholder": True},
            {"account_id": "2" * 32, "name": "Operating bank", "code": "1010", "account_type": "BANK",
             "parent_id": "1" * 32, "placeholder": False}], "cash_accounts": ["2" * 32]}
        dialog = AccountDialog("create", {"chart": chart})
        self.addCleanup(dialog.deleteLater)
        dialog.name.setText("Savings")
        dialog.code.setText("1040")
        dialog.kind.setCurrentText("BANK")
        self.assertEqual(dialog.parent.currentData(), "c" * 32)
        self.assertEqual(dialog.parent.itemText(1), "Assets")
        values = dialog.values()
        self.assertEqual(values["name"], "Savings")
        self.assertEqual(values["account_type"], "BANK")
        self.assertEqual(values["parent_id"], "c" * 32)
        self.assertFalse(values["placeholder"])
        self.assertEqual(len(dialog.command_id), 36)

    def test_edit_dialog_returns_parent_and_placeholder_and_excludes_self_and_children(self):
        from aera.ui.shell import AccountDialog
        chart = {"root_id": "c" * 32, "accounts": [
            {"account_id": "1" * 32, "name": "Assets", "code": "1000", "account_type": "ASSET",
             "parent_id": "c" * 32, "placeholder": True},
            {"account_id": "2" * 32, "name": "Operating bank", "code": "1010", "account_type": "BANK",
             "parent_id": "1" * 32, "placeholder": False},
            {"account_id": "3" * 32, "name": "Savings", "code": "1020", "account_type": "BANK",
             "parent_id": "1" * 32, "placeholder": False},
            {"account_id": "4" * 32, "name": "Sub group", "code": "1030", "account_type": "ASSET",
             "parent_id": "1" * 32, "placeholder": True}], "cash_accounts": []}
        dialog = AccountDialog("edit", {"chart": chart}, "1" * 32)
        self.addCleanup(dialog.deleteLater)
        choices = [dialog.parent.itemData(i) for i in range(dialog.parent.count())]
        self.assertNotIn("1" * 32, choices)  # the account itself
        self.assertIn("c" * 32, choices)
        self.assertNotIn("2" * 32, choices)  # non-placeholder accounts are not parent choices
        self.assertTrue(dialog.placeholder.isChecked())
        values = dialog.values()
        self.assertEqual(values["parent_id"], "c" * 32)
        self.assertTrue(values["placeholder"])

    def test_edit_dialog_excludes_a_child_placeholder_from_parent_choices(self):
        from aera.ui.shell import AccountDialog
        chart = {"root_id": "c" * 32, "accounts": [
            {"account_id": "1" * 32, "name": "Group", "code": "1000", "account_type": "ASSET",
             "parent_id": "c" * 32, "placeholder": True},
            {"account_id": "4" * 32, "name": "Child group", "code": "1030", "account_type": "ASSET",
             "parent_id": "1" * 32, "placeholder": True}], "cash_accounts": []}
        dialog = AccountDialog("edit", {"chart": chart}, "1" * 32)
        self.addCleanup(dialog.deleteLater)
        choices = [dialog.parent.itemData(i) for i in range(dialog.parent.count())]
        self.assertNotIn("4" * 32, choices)
        self.assertIn("c" * 32, choices)


if __name__ == "__main__":
    unittest.main()
