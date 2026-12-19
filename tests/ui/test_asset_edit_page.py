import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera.company_records import update_group
from aera.storage import CompanyStore
from aera.ui.assets_page import AssetDialog, AssetsLoansPage, DisposeAssetDialog, LoanDialog
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])


def asset_fields(**overrides):
    fields = {"description": "Synthetic van", "acquisition_date": "2026-01-15",
              "placed_in_service": "2026-02-01", "cost": "1500.00", "salvage": "0.00",
              "useful_life_years": 3, "depreciable": True,
              "depreciable_reason": "Book depreciation under company policy", "business_use_pct": "100"}
    fields.update(overrides)
    return fields


def loan_fields(**overrides):
    fields = {"name": "Synthetic loan", "principal": "12000.00", "annual_rate": "6",
              "periods": 12, "start_date": "2026-01-01"}
    fields.update(overrides)
    return fields


def _mark(path, group, key, record_id, field, value):
    def mutate(items):
        out = []
        for item in items:
            if isinstance(item, dict) and item.get(key) == record_id:
                item = dict(item)
                item[field] = value
            out.append(item)
        return out, None
    update_group(CompanyStore(path), group, list, mutate)


class AssetEditPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.config = Path(self.folder.name) / "config"
        self.win = MainWindow(self.config)
        self.addCleanup(self.win.close)

    def _page(self):
        self.win.load_demo_company()
        self.win.open_page("assets")
        return self.win.tabs.currentWidget()

    def test_no_company_buttons_and_methods(self):
        page = AssetsLoansPage(self.win)
        for label in ("Add asset...", "Edit asset...", "Dispose asset...", "Add loan...", "Edit loan..."):
            self.assertIn(label, page.buttons)
        self.assertIsNone(page.do_update_asset("missing", {"description": "x"}))
        self.assertIn("No company is open", page.notice.text())
        self.assertIsNone(page.do_update_loan("missing", {"name": "x"}))
        self.assertIn("No company is open", page.notice.text())
        self.assertIsNone(page.do_dispose_asset("missing", "2027-06-15", "100.00"))
        self.assertIn("No company is open", page.notice.text())

    def test_edit_and_dispose_asset_flow(self):
        page = self._page()
        asset = page.do_add_asset(asset_fields())
        self.assertIsNotNone(asset)
        updated = page.do_update_asset(asset["asset_id"], {"description": "Synthetic van 2", "cost": "1500.00"})
        self.assertIsNotNone(updated)
        self.assertEqual(page.asset_table.item(0, 0).text(), "Synthetic van 2")
        self.assertEqual(page.asset_table.item(0, 2).text(), "1500.00")
        self.assertIn("Asset updated", page.notice.text())
        # third depreciation year-end is 2029-01-31; two full years are done on 2028-06-15
        summary = page.do_dispose_asset(asset["asset_id"], "2028-06-15", "900.00", "Sold")
        self.assertIsNotNone(summary)
        self.assertEqual((summary["accumulated"], summary["gain_loss"], summary["kind"]),
                         (D("1000.00"), D("400.00"), "gain"))
        self.assertEqual(page.asset_table.item(0, 8).text(), "2028-06-15")
        self.assertIn("Asset disposed on 2028-06-15", page.notice.text())
        self.assertIn("gain 400.00", page.notice.text())
        self.assertIn("Nothing was posted", page.notice.text())
        self.assertIsNone(page.do_dispose_asset(asset["asset_id"], "2028-06-15", "900.00"))
        self.assertIn("Asset not disposed:", page.notice.text())
        self.assertIn("already disposed", page.notice.text())
        self.assertIsNone(page.do_update_asset(asset["asset_id"], {"description": "Changed"}))
        self.assertIn("Asset not saved:", page.notice.text())
        page.asset_table.selectRow(0)
        self.assertEqual(page.schedule.rowCount(), 3)
        self.assertIn("disposed 2028-06-15", page.schedule_label.text())

    def test_dispose_refusal_shows_message_and_saves_nothing(self):
        page = self._page()
        asset = page.do_add_asset(asset_fields())
        self.assertIsNone(page.do_dispose_asset(asset["asset_id"], "2026-01-01", "100.00"))
        self.assertIn("Asset not disposed:", page.notice.text())
        self.assertIn("placed-in-service", page.notice.text())
        self.assertEqual(page.asset_table.item(0, 8).text(), "")

    def test_edit_loan_flow(self):
        page = self._page()
        loan = page.do_add_loan(loan_fields())
        self.assertIsNotNone(loan)
        updated = page.do_update_loan(loan["loan_id"], {
            "name": "Synthetic loan 2", "principal": "6000.00", "annual_rate": "6", "periods": 6,
            "start_date": "2026-01-01"})
        self.assertIsNotNone(updated)
        self.assertEqual(page.loan_table.item(0, 0).text(), "Synthetic loan 2")
        self.assertEqual(page.loan_table.item(0, 2).text(), "6000.00")
        self.assertEqual(page.loan_table.item(0, 4).text(), "6")
        self.assertIn("Loan updated", page.notice.text())
        self.assertIsNone(page.do_update_loan(loan["loan_id"], {"principal": "0"}))
        self.assertIn("Loan not saved:", page.notice.text())

    def test_posted_records_refuse_edit(self):
        page = self._page()
        asset = page.do_add_asset(asset_fields())
        loan = page.do_add_loan(loan_fields())
        path = self.win.workspace.path
        _mark(path, "assets", "asset_id", asset["asset_id"], "posted_years", [1])
        _mark(path, "loans", "loan_id", loan["loan_id"], "posted_periods", [1])
        self.assertIsNone(page.do_update_asset(asset["asset_id"], {"description": "Changed"}))
        self.assertIn("posted depreciation", page.notice.text())
        self.assertIsNone(page.do_update_loan(loan["loan_id"], {"name": "Changed"}))
        self.assertIn("posted payments", page.notice.text())

    def test_dialogs_prefill_for_edit_and_disposal(self):
        page = self._page()
        accounts = [("acct-a", "Synthetic asset", "ASSET"), ("acct-l", "Synthetic loan", "LIABILITY")]
        asset = page.do_add_asset(asset_fields(asset_account_id="acct-a"))
        asset_dialog = AssetDialog(accounts, record=asset)
        self.assertEqual(asset_dialog.windowTitle(), "Edit fixed asset")
        values = asset_dialog.values()
        self.assertEqual((values["description"], values["cost"], values["placed_in_service"],
                          values["useful_life_years"], values["asset_account_id"]),
                         ("Synthetic van", "1500.00", "2026-02-01", 3, "acct-a"))
        asset_dialog.description.setText("Changed in dialog")
        asset_dialog.cost.setText("1800.00")
        self.assertEqual(asset_dialog.values()["description"], "Changed in dialog")
        self.assertEqual(asset_dialog.values()["cost"], "1800.00")
        loan = page.do_add_loan(loan_fields(loan_account_id="acct-l"))
        loan_dialog = LoanDialog(accounts, record=loan)
        self.assertEqual(loan_dialog.windowTitle(), "Edit loan")
        values = loan_dialog.values()
        self.assertEqual((values["name"], values["principal"], values["annual_rate"], values["periods"],
                          values["start_date"], values["loan_account_id"]),
                         ("Synthetic loan", "12000.00", "6", 12, "2026-01-01", "acct-l"))
        dispose = DisposeAssetDialog()
        dispose.disposal_date.setText("2028-06-15")
        dispose.proceeds.setText("900.00")
        dispose.note.setText("Sold")
        self.assertEqual(dispose.values(), {"disposal_date": "2028-06-15", "proceeds": "900.00", "note": "Sold"})


if __name__ == "__main__":
    unittest.main()
