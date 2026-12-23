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
        for action in ("create", "edit"):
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
        self.assertIn("delete", page.notice.text())
        page.import_button.click()
        self.assertIn("import", page.notice.text())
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
        self.assertEqual(dialog.parent.currentData(), "1" * 32)  # the group follows the type
        self.assertEqual(dialog.parent.itemText(1), "Assets")
        values = dialog.values()
        self.assertEqual(values["name"], "Savings")
        self.assertEqual(values["account_type"], "BANK")
        self.assertEqual(values["parent_id"], "1" * 32)
        self.assertFalse(values["placeholder"])
        self.assertEqual(len(dialog.command_id), 36)

    def test_dialog_edit_offers_parent_and_placeholder_and_excludes_self_and_children(self):
        from aera.ui.shell import AccountDialog
        chart = {"root_id": "c" * 32, "accounts": [
            {"account_id": "1" * 32, "name": "Assets", "code": "1000", "account_type": "ASSET",
             "parent_id": "c" * 32, "placeholder": True},
            {"account_id": "2" * 32, "name": "Operating bank", "code": "1010", "account_type": "BANK",
             "parent_id": "1" * 32, "placeholder": False},
            {"account_id": "3" * 32, "name": "Bank sub-group", "code": "1011", "account_type": "ASSET",
             "parent_id": "2" * 32, "placeholder": True}], "cash_accounts": ["2" * 32]}
        dialog = AccountDialog("edit", {"chart": chart}, account_id="2" * 32)
        self.addCleanup(dialog.deleteLater)
        offered = [dialog.parent.itemData(i) for i in range(dialog.parent.count())]
        self.assertEqual(offered, ["c" * 32, "1" * 32])
        self.assertEqual(dialog.parent.currentData(), "1" * 32)
        self.assertFalse(dialog.placeholder.isChecked())
        dialog.placeholder.setChecked(True)
        dialog.parent.setCurrentIndex(0)
        values = dialog.values()
        self.assertEqual(values["parent_id"], "c" * 32)
        self.assertTrue(values["placeholder"])
        self.assertEqual((values["name"], values["code"], values["account_type"]),
                         ("Operating bank", "1010", "BANK"))

    def test_accounts_page_deletes_and_imports_chart_on_a_real_company_double(self):
        from unittest.mock import patch

        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QFileDialog, QMessageBox

        from aera import chart_records
        from tests.test_chart_accounts_controlled import ControlledLedgerEngine
        engine = ControlledLedgerEngine()
        path = Path(self.folder.name) / "Controlled.aera"
        CompanyService(engine).create(path, name="Controlled synthetic")
        company = CompanyStore(path).read().metadata["company_id"]
        cash = __import__("uuid").uuid5(__import__("uuid").NAMESPACE_URL, company + "|1020").hex
        self.win._open(services.open_company(path, engine))
        self.win.open_page("accounts")
        page = self.win.tabs.currentWidget()
        for i in range(page.tree.topLevelItemCount()):
            group = page.tree.topLevelItem(i)
            for j in range(group.childCount()):
                if group.child(j).data(0, Qt.UserRole) == cash:
                    page.tree.setCurrentItem(group.child(j))
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            page.delete_button.click()
        self.assertIn("deleted", page.notice.text())
        chart = chart_records.read_chart(CompanyStore(path))
        self.assertNotIn(cash, {a["account_id"] for a in chart["accounts"]})
        csv_path = Path(self.folder.name) / "chart.csv"
        csv_path.write_text("code,name,type,parent_code,placeholder\n"
                            "7000,Imported group,ASSET,,true\n"
                            "7010,Imported bank,BANK,7000,false\n", encoding="utf-8")
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(csv_path), "Chart files (*.csv)")):
            page.import_button.click()
        self.assertIn("Imported 2 account(s)", page.notice.text())
        chart = chart_records.read_chart(CompanyStore(path))
        self.assertEqual({a["name"] for a in chart["accounts"]} >= {"Imported group", "Imported bank"}, True)


if __name__ == "__main__":
    unittest.main()
