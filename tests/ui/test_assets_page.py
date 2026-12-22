import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from unittest import mock

from PySide6.QtWidgets import QApplication, QLabel

from aera.assets import Asset, AssetError
from aera.loans import LoanRecord
from aera.ui.assets_page import AssetsLoansPage, AssetDialog, LoanDialog, STATUS
from aera.ui.shell import MainWindow
from aera.ui import services

APP = QApplication.instance() or QApplication([])


class AssetsPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def test_page_lists_no_saved_assets_for_a_demo_company(self):
        self.win.load_demo_company()
        self.win.open_page("assets")
        page = self.win.tabs.currentWidget()
        self.assertIsInstance(page, AssetsLoansPage)
        self.assertEqual(page.status.text(), STATUS)
        self.assertEqual(page.list_label.text(), "No saved fixed assets.")
        self.assertEqual(page.list_label_loans.text(), "No saved loans.")

    def test_page_lists_saved_asset_and_loan(self):
        self.win.load_demo_company()
        asset = Asset("A1", "Synthetic laptop", "2026-01-10", "2026-01-15", D("1000.00"), True,
                      "Equipment over one year", D("100"))
        services.save_asset(self.win.workspace, asset)
        services.save_loan(self.win.workspace, LoanRecord("L1", "Synthetic loan", D("5000.00"), D("0.05"), 12))
        self.win.open_page("assets")
        page = self.win.tabs.currentWidget()
        self.assertIn("A1: Synthetic laptop", page.list_label.text())
        self.assertIn("L1: Synthetic loan", page.list_label_loans.text())

    def test_asset_dialog_builds_an_asset_and_rejects_bad_cost(self):
        dialog = AssetDialog()
        for key, value in (("asset_id", "A2"), ("description", "Synthetic printer"),
                           ("acquisition_date", "2026-02-01"), ("placed_in_service", "2026-02-02"),
                           ("cost", "250.00"), ("business_use_pct", "100"),
                           ("depreciable_reason", "Equipment over one year")):
            dialog.fields[key].setText(value)
        asset = dialog.asset()
        self.assertEqual(asset.asset_id, "A2")
        self.assertEqual(asset.cost_basis, D("250.00"))
        dialog.fields["cost"].setText("not-a-number")
        with self.assertRaises(AssetError):
            dialog.asset()

    def test_loan_dialog_round_trip_and_new_asset_action_saves(self):
        self.win.load_demo_company()
        self.win.open_page("assets")
        page = self.win.tabs.currentWidget()
        dialog = AssetDialog()
        for key, value in (("asset_id", "A3"), ("description", "Synthetic desk"),
                           ("acquisition_date", "2026-03-01"), ("placed_in_service", "2026-03-01"),
                           ("cost", "400.00"), ("business_use_pct", "100"),
                           ("depreciable_reason", "Office furniture over one year")):
            dialog.fields[key].setText(value)
        with mock.patch.object(AssetDialog, "exec", return_value=1), \
                mock.patch("aera.ui.assets_page.AssetDialog", return_value=dialog):
            page.new_asset()
        self.assertIn("A3: Synthetic desk", page.list_label.text())

    def test_loan_dialog_and_delete(self):
        self.win.load_demo_company()
        loan = LoanRecord("L2", "Synthetic auto loan", D("9000.00"), D("0.06"), 36)
        services.save_loan(self.win.workspace, loan)
        dialog = LoanDialog(loan=loan)
        self.assertEqual(dialog.loan().loan_id, "L2")
        self.win.open_page("assets")
        page = self.win.tabs.currentWidget()
        with mock.patch("aera.ui.assets_page.QInputDialog.getItem", return_value=("L2", True)):
            page.delete_loan()
        self.assertEqual(page.list_label_loans.text(), "No saved loans.")


if __name__ == "__main__":
    unittest.main()
