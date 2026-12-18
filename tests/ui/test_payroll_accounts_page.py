"""Payroll page account set-up: the two choices (create or map existing) and the mapping table.
Offscreen Qt with a labelled controlled ledger double; not native GnuCash."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from unittest import mock
from uuid import NAMESPACE_URL, uuid5

from PySide6.QtWidgets import QApplication

from aera.chart_records import read_chart
from aera.company import CompanyService
from aera.payroll_accounts import PAYROLL_ROLES
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.shell import MainWindow
from test_chart_accounts_controlled import ControlledLedgerEngine

APP = QApplication.instance() or QApplication([])
CHOICE = "aera.ui.payroll_page.QInputDialog.getItem"
TEXT = "aera.ui.payroll_page.QInputDialog.getText"


class PayrollAccountsPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)
        self.path = Path(self.folder.name) / "setup.aera"
        self.service = CompanyService(ControlledLedgerEngine())
        self.service.create(self.path, name="Synthetic payroll setup")
        self.workspace = services.Workspace(self.path, "Synthetic payroll setup", False, self.service)
        self.win._open(self.workspace)
        self.win.open_page("payroll")
        self.page = self.win.tabs.currentWidget()

    def statuses(self):
        return [self.page.role_table.item(r, 3).text() for r in range(self.page.role_table.rowCount())]

    def test_mapping_table_lists_every_role_as_unset_at_first(self):
        self.assertEqual(self.page.role_table.rowCount(), len(PAYROLL_ROLES))
        self.assertEqual(set(self.statuses()), {"unset"})
        self.assertIn("no payroll journal accounts", self.page.accounts_note.text())

    def test_create_choice_creates_missing_accounts_and_maps_them(self):
        with mock.patch(CHOICE, return_value=("Create missing accounts", True)):
            self.page.setup_button.click()
        self.assertEqual(set(self.statuses()), {"mapped"})
        self.assertIn(f"Created {len(PAYROLL_ROLES)} payroll account", self.page.notice.text())
        self.assertEqual(self.page.accounts_note.text(), "")

    def test_create_choice_twice_creates_nothing_new(self):
        with mock.patch(CHOICE, return_value=("Create missing accounts", True)):
            self.page.setup_button.click()
            before = read_chart(CompanyStore(self.path))["accounts"]
            self.page.setup_button.click()
        self.assertEqual(read_chart(CompanyStore(self.path))["accounts"], before)
        self.assertIn("Created 0 payroll account", self.page.notice.text())

    def test_map_choice_offers_only_accounts_of_the_right_type_and_saves(self):
        root = read_chart(CompanyStore(self.path))["root_id"]
        bank = self.service.create_account(self.path, command_id=str(uuid5(NAMESPACE_URL, "bank")),
                                           name="Operating bank", account_type="BANK", parent_id=root,
                                           expected_generation=CompanyStore(self.path).read().generation,
                                           actor="t", approved=True).native_transaction_id
        expense = self.service.create_account(self.path, command_id=str(uuid5(NAMESPACE_URL, "wages")),
                                              name="Wages", account_type="EXPENSE", parent_id=root,
                                              expected_generation=CompanyStore(self.path).read().generation,
                                              actor="t", approved=True).native_transaction_id
        self.page.refresh()
        with mock.patch(CHOICE, return_value=("Map existing accounts", True)):
            self.page.setup_button.click()
        wages_row = [i["key"] for i in self.page.role_table_rows].index("wages")
        combo = self.page.role_table.cellWidget(wages_row, 2)
        names = [combo.itemText(i) for i in range(combo.count())]
        self.assertIn("Wages", names)
        self.assertNotIn("Operating bank", names)
        combo.setCurrentIndex(combo.findData(expense))
        self.page.save_mapping()
        self.assertEqual(self.statuses()[wages_row], "mapped")
        self.assertIn("Saved 1 payroll role mapping", self.page.notice.text())

    def test_changing_a_saved_mapping_asks_for_a_reason(self):
        with mock.patch(CHOICE, return_value=("Create missing accounts", True)):
            self.page.setup_button.click()
        self.page.refresh()
        row = [i["key"] for i in self.page.role_table_rows].index("futa")
        combo = self.page.role_table.cellWidget(row, 2)
        other = [combo.itemData(i) for i in range(combo.count()) if combo.itemData(i)
                 and combo.itemData(i) != self.page.role_table_rows[row]["account_id"]]
        self.assertTrue(other, "a second account of the same type is needed for this test")
        combo.setCurrentIndex(combo.findData(other[0]))
        with mock.patch(TEXT, return_value=("", False)):
            self.page.save_mapping()
        self.assertIn("no reason given", self.page.notice.text())
        from aera.payroll_accounts import read_mapping
        self.assertEqual(read_mapping(CompanyStore(self.path))["roles"]["futa"]["account_id"],
                         self.page.role_table_rows[row]["account_id"])


if __name__ == "__main__":
    unittest.main()
