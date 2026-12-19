import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera.company import CompanyService
from aera.postings import read_postings
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.assets_page import AssetDialog, AssetsLoansPage, LoanDialog
from aera.ui.demo import DemoEngine
from aera.ui.shell import MainWindow
from tests.test_asset_loan_posting import (ACCUM, ASSET, BANK, EXPENSE, INCOME, LIABILITY,
                                           PostingEngine, asset_fields, loan_fields)

APP = QApplication.instance() or QApplication([])


class AssetLoanPostingPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.config = Path(self.folder.name) / "config"
        self.win = MainWindow(self.config)
        self.addCleanup(self.win.close)

    def _open_synthetic(self):
        path = Path(self.folder.name) / "synthetic.aera"
        service = CompanyService(PostingEngine())
        service.create(path, name="Synthetic Assets UI")
        self.win._open(services.Workspace(path=path, name="Synthetic Assets UI", demo=False, service=service))
        return AssetsLoansPage(self.win), path

    def test_no_company_and_buttons(self):
        page = AssetsLoansPage(self.win)
        self.assertIn("Post depreciation...", page.buttons)
        self.assertIn("Post loan payments...", page.buttons)
        self.assertIsNone(page.do_post_depreciation("missing", "1"))
        self.assertIn("No company is open", page.notice.text())
        self.assertIsNone(page.do_post_loan_payments("missing", "1"))
        self.assertIn("No company is open", page.notice.text())

    def test_asset_depreciation_posts_marks_schedule_and_blocks_removal(self):
        page, path = self._open_synthetic()
        asset = page.do_add_asset(asset_fields(asset_id="asset-1"))
        self.assertIsNotNone(asset)
        result = page.do_post_depreciation("asset-1", "2")
        self.assertIsNotNone(result)
        self.assertEqual((result["posted"], result["total"]), (2, D("800.00")))
        self.assertIn("Posted 2 journals, total 800.00. 0 were already posted.", page.notice.text())
        self.assertEqual(page.asset_table.item(0, 7).text(), "1, 2")
        self.assertEqual(len(read_postings(CompanyStore(path))), 2)
        page.asset_table.selectRow(0)
        self.assertEqual([page.schedule.item(r, 4).text() for r in range(3)], ["yes", "yes", ""])
        again = page.do_post_depreciation("asset-1", 2)
        self.assertEqual(again["posted"], 0)
        self.assertIn("No journals were due to post. 2 were already posted.", page.notice.text())
        self.assertEqual(len(read_postings(CompanyStore(path))), 2)
        self.assertIsNone(page.do_post_depreciation("asset-1", "many"))
        self.assertIn("whole number", page.notice.text())
        self.assertIsNone(page.do_remove_asset("asset-1"))
        self.assertIn("posted depreciation", page.notice.text())
        self.assertEqual(page.asset_table.rowCount(), 1)

    def test_loan_payments_post_marks_schedule_and_blocks_removal(self):
        page, path = self._open_synthetic()
        loan = page.do_add_loan(loan_fields(loan_id="loan-1"))
        self.assertIsNotNone(loan)
        result = page.do_post_loan_payments("loan-1", 2)
        self.assertIsNotNone(result)
        self.assertEqual((result["posted"], result["total"]), (2, D("2065.60")))
        self.assertIn("Posted 2 journals, total 2065.60. 0 were already posted.", page.notice.text())
        self.assertEqual(page.loan_table.item(0, 7).text(), "1, 2")
        self.assertEqual(len(read_postings(CompanyStore(path))), 2)
        page.loan_table.selectRow(0)
        self.assertEqual(page.schedule.rowCount(), 12)
        self.assertEqual([page.schedule.item(r, 4).text() for r in range(3)], ["yes", "yes", ""])
        again = page.do_post_loan_payments("loan-1", 2)
        self.assertEqual(again["posted"], 0)
        self.assertIn("No journals were due to post. 2 were already posted.", page.notice.text())
        self.assertIsNone(page.do_post_loan_payments("loan-1", "x"))
        self.assertIn("whole number", page.notice.text())
        self.assertIsNone(page.do_remove_loan("loan-1"))
        self.assertIn("posted payments", page.notice.text())
        self.assertEqual(page.loan_table.rowCount(), 1)

    def test_missing_accounts_refuse_and_post_nothing(self):
        page, path = self._open_synthetic()
        page.do_add_asset(asset_fields(asset_id="plain", asset_account_id=""))
        result = page.do_post_depreciation("plain", 1)
        self.assertIsNone(result)
        self.assertIn("asset cost account", page.notice.text())
        self.assertEqual(read_postings(CompanyStore(path)), [])

    def test_no_engine_shows_message_and_posts_nothing(self):
        path = Path(self.folder.name) / "no_engine.aera"
        CompanyService(PostingEngine()).create(path, name="No engine synthetic")
        self.win._open(services.Workspace(path=path, name="No engine synthetic", demo=False, service=None))
        page = AssetsLoansPage(self.win)
        page.do_add_loan(loan_fields(loan_id="loan-1"))
        result = page.do_post_loan_payments("loan-1", 1)
        self.assertIsNone(result)
        self.assertIn("No ledger engine is available. Nothing was posted.", page.notice.text())
        self.assertEqual(read_postings(CompanyStore(path)), [])

    def test_dialogs_carry_posting_accounts(self):
        accounts = [(LIABILITY, "Synthetic liability", "LIABILITY"), (EXPENSE, "Synthetic expense", "EXPENSE"),
                    (BANK, "Synthetic bank", "BANK"), (ASSET, "Synthetic asset", "ASSET"),
                    (ACCUM, "Synthetic accumulated", "ASSET")]
        asset = AssetDialog(accounts)
        asset.description.setText("Dialog asset")
        asset.cost.setText("100.00")
        asset.asset_account_id.setCurrentIndex(asset.asset_account_id.findData(ASSET))
        asset.accumulated_account_id.setCurrentIndex(asset.accumulated_account_id.findData(ACCUM))
        asset.expense_account_id.setCurrentIndex(asset.expense_account_id.findData(EXPENSE))
        values = asset.values()
        self.assertEqual((values["asset_account_id"], values["accumulated_account_id"],
                          values["expense_account_id"]), (ASSET, ACCUM, EXPENSE))
        loan = LoanDialog(accounts)
        self.assertEqual(loan.values()["loan_account_id"], "")
        loan.loan_account_id.setCurrentIndex(loan.loan_account_id.findData(LIABILITY))
        loan.interest_account_id.setCurrentIndex(loan.interest_account_id.findData(EXPENSE))
        loan.payment_account_id.setCurrentIndex(loan.payment_account_id.findData(BANK))
        values = loan.values()
        self.assertEqual((values["loan_account_id"], values["interest_account_id"],
                          values["payment_account_id"]), (LIABILITY, EXPENSE, BANK))


if __name__ == "__main__":
    unittest.main()
