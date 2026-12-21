import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera.ui.assets_page import AssetsLoansPage, STATUS
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])


def asset_fields(**overrides):
    fields = {"description": "Synthetic van", "acquisition_date": "2026-01-15",
              "placed_in_service": "2026-02-01", "cost": "1200.00", "salvage": "0.00",
              "useful_life_years": 3, "depreciable": True,
              "depreciable_reason": "Book depreciation under company policy", "business_use_pct": "100"}
    fields.update(overrides)
    return fields


def loan_fields(**overrides):
    fields = {"name": "Synthetic loan", "principal": "12000.00", "annual_rate": "6",
              "periods": 12, "start_date": "2026-01-01"}
    fields.update(overrides)
    return fields


class AssetsPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.config = Path(self.folder.name) / "config"
        self.win = MainWindow(self.config)
        self.addCleanup(self.win.close)

    def _open_page(self, window):
        window.open_page("assets")
        return window.tabs.currentWidget()

    def test_page_explains_what_is_saved_and_has_no_company(self):
        page = self._open_page(self.win)
        self.assertIsInstance(page, AssetsLoansPage)
        self.assertEqual(page.status.text(), STATUS)
        self.assertIn("No company is open", page.notice.text())
        self.assertIn("Add asset...", page.buttons)
        self.assertIn("Add loan...", page.buttons)

    def test_asset_and_loan_are_saved_listed_with_schedule_and_persist(self):
        self.win.load_demo_company()
        page = self._open_page(self.win)
        asset = page.do_add_asset(asset_fields())
        self.assertIsNotNone(asset)
        self.assertEqual(page.asset_table.rowCount(), 1)
        self.assertEqual(page.asset_table.item(0, 0).text(), "Synthetic van")
        self.assertEqual(page.asset_table.item(0, 2).text(), "1200.00")
        self.assertEqual(page.asset_table.item(0, 6).text(), "400.00")
        page.asset_table.selectRow(0)
        self.assertEqual(page.schedule.rowCount(), 3)
        self.assertIn("Synthetic van", page.schedule_label.text())

        loan = page.do_add_loan(loan_fields())
        self.assertIsNotNone(loan)
        self.assertEqual(page.loan_table.rowCount(), 1)
        self.assertEqual(page.loan_table.item(0, 5).text(), "1032.80")
        page.loan_table.selectRow(0)
        self.assertEqual(page.schedule.rowCount(), 12)

        reopened = MainWindow(self.config)
        self.addCleanup(reopened.close)
        reopened.load_demo_company()
        second = self._open_page(reopened)
        self.assertEqual(second.asset_table.rowCount(), 1)
        self.assertEqual(second.loan_table.rowCount(), 1)

        self.assertIsNotNone(second.do_remove_asset(asset["asset_id"]))
        self.assertIsNotNone(second.do_remove_loan(loan["loan_id"]))
        self.assertEqual(second.asset_table.rowCount(), 0)
        self.assertEqual(second.loan_table.rowCount(), 0)

    def test_invalid_input_is_refused_and_nothing_is_saved(self):
        self.win.load_demo_company()
        page = self._open_page(self.win)
        self.assertIsNone(page.do_add_asset(asset_fields(cost="-5.00")))
        self.assertIn("not saved", page.notice.text())
        self.assertEqual(page.asset_table.rowCount(), 0)
        self.assertIsNone(page.do_add_loan(loan_fields(periods=0)))
        self.assertIn("not saved", page.notice.text())
        self.assertEqual(page.loan_table.rowCount(), 0)

    def test_loan_statement_import_and_split_buttons_are_wired(self):
        self.win.load_demo_company()
        page = self._open_page(self.win)
        self.assertIn("Import statement...", page.buttons)
        self.assertIn("Post import split...", page.buttons)
        loan = page.do_add_loan(loan_fields())
        text = ("period,interest,principal,payment,closing_balance,source\n"
                "1,60.00,972.80,1032.80,11027.20,January statement\n")
        result = page.do_import_loan_statement(loan["loan_id"], text, "Synthetic statement")
        self.assertIsNotNone(result)
        self.assertEqual(result["imported"], 1)
        self.assertIn("Imported 1 statement rows", page.notice.text())
        refused = page.do_post_loan_import_split(
            loan["loan_id"], 1, "manual", "Synthetic statement", manual=("60.00", "972.80", "0", "0"))
        self.assertIsNone(refused)
        self.assertIn("not posted", page.notice.text())
        bad = page.do_import_loan_statement(loan["loan_id"], "period,interest\n1,2\n", "Bad")
        self.assertIsNone(bad)
        self.assertIn("not imported", page.notice.text())


if __name__ == "__main__":
    unittest.main()
