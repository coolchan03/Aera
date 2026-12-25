import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from unittest import mock

from PySide6.QtWidgets import QApplication, QDialog, QLabel

from aera.assets import Asset, AssetError
from aera.loans import LoanRecord
from aera.ui.assets_page import AssetsLoansPage, AssetDialog, LoanDialog, STATUS
from aera.ui.shell import MainWindow
from aera.ui import services

APP = QApplication.instance() or QApplication([])


def table_cells(table):
    return [[table.item(row, column).text() if table.item(row, column) else ""
             for column in range(table.columnCount())] for row in range(table.rowCount())]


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
        self.assertEqual(page.assets_table.rowCount(), 0)
        self.assertEqual(page.loans_table.rowCount(), 0)

    def test_page_lists_saved_asset_and_loan(self):
        self.win.load_demo_company()
        asset = Asset("A1", "Synthetic laptop", "2026-01-10", "2026-01-15", D("1000.00"), True,
                      "Equipment over one year", D("100"))
        services.save_asset(self.win.workspace, asset)
        services.save_loan(self.win.workspace, LoanRecord("L1", "Synthetic loan", D("5000.00"), D("0.05"), 12))
        self.win.open_page("assets")
        page = self.win.tabs.currentWidget()
        self.assertEqual(page.list_label.text(), "1 saved asset.")
        self.assertEqual(page.list_label_loans.text(), "1 saved loan.")
        asset_rows = table_cells(page.assets_table)
        self.assertEqual((asset_rows[0][0], asset_rows[0][1]), ("A1", "Synthetic laptop"))
        self.assertEqual(asset_rows[0][4], "1,000.00")
        loan_rows = table_cells(page.loans_table)
        self.assertEqual((loan_rows[0][0], loan_rows[0][1]), ("L1", "Synthetic loan"))
        self.assertEqual(loan_rows[0][2], "5,000.00")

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
        self.assertIn(["A3", "Synthetic desk"], [row[:2] for row in table_cells(page.assets_table)])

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
        self.assertEqual(page.loans_table.rowCount(), 0)

    def test_tables_filter_by_search_and_actions_use_the_selected_row(self):
        self.win.load_demo_company()
        for asset in (Asset("A1", "Synthetic laptop", "2026-01-10", "2026-01-15", D("1000.00"), True,
                            "Equipment over one year", D("100")),
                      Asset("A2", "Synthetic printer", "2026-02-10", "2026-02-15", D("400.00"), True,
                            "Equipment over one year", D("100"))):
            services.save_asset(self.win.workspace, asset)
        self.win.open_page("assets")
        page = self.win.tabs.currentWidget()
        self.assertEqual(page.assets_table.rowCount(), 2)
        page.asset_search.setText("printer")
        self.assertEqual([row[0] for row in table_cells(page.assets_table)], ["A2"])
        self.assertEqual(page.list_label.text(), "1 of 2 assets shown.")
        page.asset_search.setText("nothing")
        self.assertEqual(page.assets_table.rowCount(), 0)
        self.assertEqual(page.list_label.text(), "No assets match the search.")
        page.asset_search.setText("")
        row = next(r for r in range(page.assets_table.rowCount()) if page.assets_table.item(r, 0).text() == "A1")
        page.assets_table.selectRow(row)
        page.delete_asset()
        self.assertEqual([cells[0] for cells in table_cells(page.assets_table)], ["A2"])
        self.assertEqual(page.list_label.text(), "1 saved asset.")


    def test_more_tools_lists_every_tool_and_passes_the_selected_asset(self):
        self.win.load_demo_company()
        services.save_asset(self.win.workspace, Asset("A1", "Synthetic truck", "2026-01-10", "2026-01-15",
                                                      D("1000.00"), True, "Wears out in use", D("100")))
        self.win.open_page("assets")
        page = self.win.tabs.currentWidget()
        self.assertEqual(set(page.tool_actions),
                         {"Property purchase", "Tax depreciation", "Market value", "Repair check", "Leases"})
        page.assets_table.selectRow(0)
        with mock.patch("aera.ui.asset_tools.MarketValueDialog") as market:
            market.return_value.exec.return_value = 0
            page.tool_actions["Market value"].trigger()
        self.assertEqual(market.call_args.args[0], self.win.workspace)
        self.assertEqual(market.call_args.kwargs.get("asset_id"), "A1")
        with mock.patch("aera.ui.asset_tools.TaxDepreciationDialog") as tax:
            tax.return_value.exec.return_value = 0
            page.tool_actions["Tax depreciation"].trigger()
        self.assertEqual(tax.call_args.kwargs.get("asset_id"), "A1")
        with mock.patch("aera.ui.asset_tools.RepairCheckDialog") as repair:
            repair.return_value.exec.return_value = 0
            page.tool_actions["Repair check"].trigger()
        self.assertEqual(repair.call_args.kwargs.get("asset_id"), "A1")
        with mock.patch("aera.ui.asset_tools.LeasesDialog") as leases:
            leases.return_value.exec.return_value = 0
            page.tool_actions["Leases"].trigger()
        self.assertEqual(leases.call_args.args[0], self.win.workspace)

    def test_property_purchase_tool_saves_land_and_building_from_the_dialog_values(self):
        self.win.load_demo_company()
        self.win.open_page("assets")
        page = self.win.tabs.currentWidget()
        values = {"land_id": "LAND", "building_id": "BLDG", "description": "Elm St",
                  "acquisition_date": "2025-03-01", "placed_in_service": "2025-03-01", "total_cost": "125000.00",
                  "land_value": "25000", "building_value": "100000", "allocation_basis": "Assessment",
                  "business_use_pct": "100"}
        with mock.patch("aera.ui.asset_tools.PropertyPurchaseDialog") as prop, \
                mock.patch("aera.ui.assets_page.QMessageBox.information") as info:
            prop.return_value.exec.return_value = QDialog.Accepted
            prop.return_value.values.return_value = values
            page.tool_actions["Property purchase"].trigger()
        saved = {a.asset_id: a for a in services.list_assets(self.win.workspace)}
        self.assertEqual((saved["LAND"].cost, saved["LAND"].depreciable, saved["BLDG"].cost, saved["BLDG"].depreciable),
                         (D("25000.00"), False, D("100000.00"), True))
        self.assertIn("Next, set how the building is depreciated under Tax depreciation.", info.call_args.args[2])
        self.assertEqual(page.assets_table.rowCount(), 2)


if __name__ == "__main__":
    unittest.main()
