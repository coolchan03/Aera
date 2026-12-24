"""Loan, lease, tax depreciation, property, market value and repair screens. Synthetic data only."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera.assets import Asset
from aera.loans import LoanRecord
from aera.ui import asset_tools, entry_service, services
from aera.ui.assets_page import LoanDialog, LoanScheduleDialog
from tests.test_chart_accounts_controlled import ControlledLedgerEngine

APP = QApplication.instance() or QApplication([])


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ws = services.create_company(Path(folder.name) / "S.aera", "S", ControlledLedgerEngine())
        rows = entry_service.accounts(self.ws)
        self.ids = {name: identity for identity, name, _kind in rows}
        self.expense = next(i for i, _n, k in rows if k == "EXPENSE")


class LoanScreenTests(Base):
    def test_loan_dialog_reads_rate_changes_and_day_basis(self):
        dialog = LoanDialog()
        for key, value in (("loan_id", "D"), ("name", "Daily"), ("principal", "10000.00"), ("annual_rate", "0.073"),
                           ("periods", "2"), ("first_payment", "2027-02-01")):
            dialog.fields[key].setText(value)
        dialog.day_basis.setCurrentIndex(dialog.day_basis.findData(365))
        dialog.start_date.setText("2027-01-01")
        dialog.rate_changes.setText("2 0.08 Lender notice")
        loan = dialog.loan()
        self.assertEqual((loan.day_basis, loan.rate_changes), (365, ((2, D("0.08"), "Lender notice"),)))
        again = LoanDialog(loan=loan)
        self.assertEqual(again.loan(), loan)
        again.rate_changes.setText("two")
        with self.assertRaises(ValueError):
            again.loan()

    def test_schedule_dialog_checks_a_statement_and_approves_a_split(self):
        services.save_loan(self.ws, LoanRecord("L-1", "Van", D("3000.00"), D("0.12"), 3, 12, "2027-02-01"))
        dialog = LoanScheduleDialog(self.ws, services.list_loans(self.ws)[0])
        dialog.table.selectRow(0)
        dialog.check_statement({"interest": "30.00", "principal": "990.07", "statement_date": "2027-02-05",
                                "source": "Statement"})
        self.assertEqual(dialog.notice.text(), "The statement matches the schedule.")
        dialog.approve_rule({"amount": "1020.07", "fees": "0", "escrow": "0", "approved_by": "Alex",
                             "source": "Loan agreement"})
        self.assertIn("1020.07", dialog.notice.text())
        dialog.interest_account.setCurrentIndex(dialog.interest_account.findData(self.expense))
        dialog.record()
        self.assertEqual(dialog.notice.text(), "Payment 1 is in the books.")


class LeaseScreenTests(Base):
    def test_a_lease_is_added_paid_posted_and_tied_out(self):
        from aera.lease_accounting import LeaseAccounting
        from datetime import date
        services.save_new_lease(self.ws, LeaseAccounting(
            lease_id="office", policy="asc842_operating", commencement=date(2026, 1, 1),
            payments=("1000.00",) * 12, timing="arrears", annual_rate_percent="6", source_id="lease",
            approved_by="Alex"))
        dialog = asset_tools.LeasesDialog(self.ws)
        for role, account in (("right_of_use", self.ids["Equipment"]), ("liability", self.ids["Loans payable"]),
                              ("cash", self.ids["Operating bank"]), ("expense", self.expense)):
            dialog.accounts[role].setCurrentIndex(dialog.accounts[role].findData(account))
        dialog.post_commencement()
        self.assertEqual(dialog.notice.text(), "commencement is in the books.")
        dialog.table.selectRow(0)
        dialog.source.setText("bank-1")
        dialog.record_payment()
        dialog.table.selectRow(0)
        dialog.post_payment()
        dialog.table.selectRow(0)
        dialog.post_cost()
        dialog.table.selectRow(0)
        dialog.tie_out()
        self.assertTrue(dialog.notice.text().startswith("Ties out."), dialog.notice.text())
        self.assertEqual(dialog.table.item(0, 8).text(), "payment, cost")


class AssetToolTests(Base):
    def test_tax_report_property_and_repair(self):
        services.add_real_property(self.ws, land_id="LAND", building_id="BLDG", description="Elm St",
                                   acquisition_date="2025-03-01", placed_in_service="2025-03-01",
                                   total_cost="125000.00", land_value="25000", building_value="100000",
                                   allocation_basis="Assessment")
        dialog = asset_tools.TaxDepreciationDialog(self.ws)
        dialog.asset.setCurrentIndex(dialog.asset.findData("BLDG"))
        dialog.years.setCurrentIndex(dialog.years.findData("39"))
        dialog.source.setText("2025 return")
        dialog.save()
        self.assertEqual(dialog.notice.text(), "Saved.")
        dialog.year.setText("2025")
        dialog.report()
        # Building 125,000 x 100,000 / 125,000 = 100,000; Table A-7a, March: 2.033% = 2,033.00.
        self.assertEqual(dialog.notice.text(), "Total 2,033.00.")
        self.assertIn("expense", asset_tools.repair_text("2000", {}).lower())
        self.assertIn("Review it", asset_tools.repair_text("2000", {"betterment": True}))


if __name__ == "__main__":
    unittest.main()
