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


def _lease(**changes):
    from datetime import date
    from aera.lease_accounting import LeaseAccounting
    terms = {"lease_id": "office", "policy": "asc842_operating", "commencement": date(2026, 1, 1),
             "payments": ("1000.00",) * 12, "timing": "arrears", "annual_rate_percent": "6",
             "source_id": "lease-agreement", "approved_by": "Alex"}
    terms.update(changes)
    return LeaseAccounting(**terms)


def _save_asset(ws, asset_id="TRUCK", cost="1000.00"):
    services.save_asset(ws, Asset(asset_id, f"Synthetic {asset_id.lower()}", "2025-01-05", "2025-01-05",
                                  D(cost), True, "Wears out in use", D("100")))


class RepairReviewDialogTests(Base):
    def test_all_questions_are_used_and_an_improvement_is_recorded_once(self):
        _save_asset(self.ws)
        dialog = asset_tools.RepairCheckDialog(self.ws, asset_id="TRUCK", on="2026-04-01")
        self.assertEqual(dialog.asset.currentData(), "TRUCK")
        self.assertTrue(dialog.checks["per_invoice_or_item"].isChecked())
        self.assertTrue(dialog.checks["de_minimis_election"].isChecked())
        dialog.amount.setText("900")
        self.assertEqual(dialog.check()["status"], "expense")
        self.assertIn("You can expense it", dialog.result.text())
        dialog.checks["betterment"].setChecked(True)
        self.assertEqual(dialog.check()["status"], "review")
        self.assertIn("Review it before expensing", dialog.result.text())
        self.assertIn("betterment", dialog.result.text())
        self.assertIn("26 CFR 1.263(a)-3", dialog.result.text())
        dialog.checks["betterment"].setChecked(False)
        dialog.checks["de_minimis_election"].setChecked(False)
        self.assertIn("No de minimis safe harbor election", dialog.check()["warnings"][0])
        dialog.checks["de_minimis_election"].setChecked(True)
        dialog.amount.setText("not-a-number")
        self.assertIsNone(dialog.check())
        self.assertTrue(dialog.result.text().startswith("Not checked:"))
        dialog.amount.setText("900")
        dialog.improvement_id.setText("IMP-900")
        self.assertTrue(dialog.record_improvement())
        self.assertIn("Cost basis is now 1900.00", dialog.notice.text())
        self.assertIn("not posted to the ledger", dialog.notice.text())
        truck = services.list_assets(self.ws)[0]
        self.assertEqual(truck.cost_basis, D("1900.00"))
        self.assertEqual([(i.improvement_id, i.date, i.amount) for i in truck.improvements],
                         [("IMP-900", "2026-04-01", D("900.00"))])
        self.assertFalse(dialog.record_improvement())
        self.assertIn("already recorded", dialog.notice.text())
        self.assertEqual(services.list_assets(self.ws)[0].cost_basis, D("1900.00"))

    def test_recording_needs_an_asset_and_a_good_amount(self):
        _save_asset(self.ws, "LATHE", "2000.00")
        dialog = asset_tools.RepairCheckDialog(self.ws)
        dialog.amount.setText("500")
        self.assertFalse(dialog.record_improvement())
        self.assertEqual(dialog.notice.text(), "Choose the asset this work improves.")
        dialog.asset.setCurrentIndex(dialog.asset.findData("LATHE"))
        dialog.on.setText("2025-01-01")
        self.assertFalse(dialog.record_improvement())
        self.assertIn("predate", dialog.notice.text())
        self.assertEqual(services.list_assets(self.ws)[0].cost_basis, D("2000.00"))


class PropertyPurchaseDialogTests(Base):
    def test_preview_shows_the_land_building_split_and_refuses_bad_values(self):
        dialog = asset_tools.PropertyPurchaseDialog()
        values = {"land_id": "LAND", "building_id": "BLDG", "description": "Elm St",
                  "acquisition_date": "2025-03-01", "placed_in_service": "2025-03-01", "total_cost": "125000.00",
                  "land_value": "25000", "building_value": "100000", "allocation_basis": "Assessment",
                  "business_use_pct": "100"}
        for key, value in values.items():
            dialog.fields[key].setText(value)
        self.assertEqual(dialog.preview(), (D("25000.00"), D("100000.00")))
        self.assertIn("Building BLDG: 100,000.00, depreciable", dialog.preview_label.text())
        self.assertIn("Land LAND: 25,000.00, not depreciated", dialog.preview_label.text())
        self.assertIn("Nothing is posted to the ledger", dialog.preview_label.text())
        self.assertEqual(dialog.values(), values)
        dialog.fields["building_value"].setText("0")
        self.assertIsNone(dialog.preview())
        self.assertTrue(dialog.preview_label.text().startswith("Not checked:"))
        dialog.fields["building_value"].setText("not-a-number")
        self.assertIsNone(dialog.preview())
        dialog.fields["building_value"].setText("100000")
        dialog.fields["allocation_basis"].setText("")
        self.assertIsNone(dialog.preview())
        self.assertIn("Say what the land and building values come from", dialog.preview_label.text())


class MarketValueDialogTests(Base):
    def setUp(self):
        super().setUp()
        _save_asset(self.ws, "TRUCK", "2500.00")
        _save_asset(self.ws, "LATHE", "2500.00")

    def test_records_a_value_and_shows_only_that_asset_history(self):
        dialog = asset_tools.MarketValueDialog(self.ws, asset_id="TRUCK")
        self.assertEqual(dialog.asset.currentData(), "TRUCK")
        self.assertEqual(dialog.history.rowCount(), 0)
        self.assertFalse(dialog.refresh_button.isEnabled())
        self.assertTrue(dialog.record({"as_of": "2026-06-30", "value": "3100.00",
                                       "provider": "appraiser", "source": "Report 7"}))
        self.assertEqual(dialog.notice.text(), "Saved. Book and tax figures do not change.")
        self.assertEqual(dialog.history.rowCount(), 1)
        self.assertEqual([dialog.history.item(0, c).text() for c in range(5)],
                         ["TRUCK", "2026-06-30", "3100.00", "appraiser", "Report 7"])
        report = {r["asset_id"]: r for r in services.market_value_report(self.ws, "2026-06-30")}
        self.assertEqual(report["TRUCK"]["market_value"], D("3100.00"))
        self.assertIsNone(report["LATHE"]["market_value"])
        on_lathe = dialog.asset.findData("LATHE")
        dialog.asset.setCurrentIndex(on_lathe)
        self.assertEqual(dialog.history.rowCount(), 0)
        self.assertFalse(dialog.record({"as_of": "2026-07-01", "value": "not-a-number",
                                        "provider": "p", "source": "s"}))
        self.assertTrue(dialog.notice.text().startswith("Not saved:"))
        self.assertIsNone(dialog.refresh_values())
        self.assertIn("No quote provider", dialog.notice.text())

    def test_connected_provider_refreshes_and_lists_missing_quotes(self):
        class Quotes:
            name = "synthetic quotes"

            def quote(self, asset, on):
                return {"value": "3100.00", "source": f"quote {on}"} if asset.asset_id == "TRUCK" else None

        dialog = asset_tools.MarketValueDialog(self.ws, asset_id="TRUCK", provider=Quotes())
        self.assertTrue(dialog.refresh_button.isEnabled())
        result = dialog.refresh_values("2026-09-30")
        self.assertEqual((len(result["recorded"]), result["no_quote"]), (1, ["LATHE"]))
        self.assertIn("Recorded 1 market value(s) from synthetic quotes as of 2026-09-30", dialog.notice.text())
        self.assertIn("No quote for: LATHE", dialog.notice.text())
        self.assertEqual(dialog.history.rowCount(), 1)
        self.assertEqual([dialog.history.item(0, c).text() for c in (0, 1, 2, 3, 4)],
                         ["TRUCK", "2026-09-30", "3100.00", "synthetic quotes", "quote 2026-09-30"])


class TaxDepreciationScreenTests(Base):
    def setUp(self):
        super().setUp()
        _save_asset(self.ws, "PRESS", "10000.00")
        self.press = services.list_assets(self.ws)[0]

    def test_saved_attribute_loads_replaces_and_deletes(self):
        dialog = asset_tools.TaxDepreciationDialog(self.ws, asset_id="PRESS")
        self.assertEqual(dialog.asset.currentData(), "PRESS")
        self.assertEqual(dialog.saved.count(), 1)
        dialog.years.setCurrentIndex(dialog.years.findData("7"))
        dialog.source.setText("2025 return")
        dialog.basis.setText("12000.00")
        self.assertTrue(dialog.save())
        self.assertEqual(dialog.notice.text(), "Saved.")
        self.assertEqual(dialog.saved.count(), 2)
        self.assertEqual(dialog.attributes_table.rowCount(), 1)
        self.assertEqual(dialog.saved.currentData(), "PRESS\tUS-federal")
        saved = services.list_tax_attributes(self.ws)[0]
        self.assertEqual((saved.recovery_years, saved.basis, saved.source), (7, D("12000.00"), "2025 return"))
        loaded = asset_tools.TaxDepreciationDialog(self.ws)
        loaded.saved.setCurrentIndex(1)
        self.assertEqual(loaded.jurisdiction.text(), "US-federal")
        self.assertEqual(loaded.basis.text(), "12000.00")
        self.assertEqual(loaded.years.currentData(), "7")
        self.assertIn("Loaded the saved attribute", loaded.notice.text())
        self.assertTrue(loaded.delete_saved())
        self.assertEqual(loaded.notice.text(), "Deleted.")
        self.assertEqual(services.list_tax_attributes(self.ws), [])
        self.assertEqual(loaded.saved.count(), 1)
        self.assertFalse(loaded.delete_saved())
        self.assertEqual(loaded.notice.text(), "Choose a saved tax attribute first.")
        loaded.basis.setText("bad")
        with self.assertRaises(ValueError):
            loaded.attribute()

    def test_report_still_names_missing_and_totals_each_year(self):
        from aera.tax_depreciation import TaxAttribute
        services.save_tax_attribute(self.ws, TaxAttribute("PRESS", "US-federal", "MACRS", "2025 return", 5))
        dialog = asset_tools.TaxDepreciationDialog(self.ws, asset_id="PRESS")
        dialog.year.setText("2025")
        result = dialog.report()
        self.assertEqual(result["total"], D("2000.00"))  # 5-year half-year 20% of 10,000
        self.assertEqual(dialog.notice.text(), "Total 2,000.00.")
        self.assertEqual(dialog.tabs.currentWidget(), dialog.table)

    def test_book_vs_tax_compares_straight_line_book_with_macrs(self):
        from aera.tax_depreciation import TaxAttribute
        dialog = asset_tools.TaxDepreciationDialog(self.ws, asset_id="PRESS")
        dialog.book_life.setText("5")
        self.assertIsNone(dialog.book_vs_tax())
        self.assertIn("Save the tax attribute", dialog.notice.text())
        services.save_tax_attribute(self.ws, TaxAttribute("PRESS", "US-federal", "MACRS", "2025 return", 5))
        rows = dialog.book_vs_tax()
        by_year = {row[0]: row for row in rows}
        self.assertEqual(len(rows), 6)  # book 2025-2029; tax recovery 2025-2030
        self.assertEqual(by_year[2025][1:4], ["2,000.00", "2,000.00", "0.00"])
        self.assertEqual(by_year[2026][1:4], ["2,000.00", "3,200.00", "1,200.00"])
        self.assertEqual(by_year[2030][1:3], ["0.00", "576.00"])
        self.assertEqual(sum(D(row[2].replace(",", "")) for row in rows), D("10000.00"))
        self.assertEqual(dialog.tabs.currentWidget(), dialog.book_tab)
        self.assertIn("Book vs tax worksheet for PRESS (US-federal) through 2030", dialog.notice.text())
        self.assertIn("Nothing is posted", dialog.notice.text())

    def test_unsupported_method_and_bad_book_inputs_do_not_make_a_schedule(self):
        from aera.tax_depreciation import TaxAttribute
        services.save_tax_attribute(self.ws, TaxAttribute("PRESS", "State-X", "other", "State form"))
        dialog = asset_tools.TaxDepreciationDialog(self.ws, asset_id="PRESS")
        dialog.jurisdiction.setText("State-X")
        dialog.book_life.setText("5")
        self.assertIsNone(dialog.book_vs_tax())
        self.assertEqual(dialog.notice.text(), "No tax schedule: Aera computes MACRS only; enter this method's figure by hand.")
        dialog.jurisdiction.setText("US-federal")
        services.save_tax_attribute(self.ws, TaxAttribute("PRESS", "US-federal", "MACRS", "2025 return", 5))
        dialog.book_life.setText("0")
        self.assertIsNone(dialog.book_vs_tax())
        self.assertTrue(dialog.notice.text().startswith("No book schedule:"))
        dialog.book_life.setText("five")
        self.assertIsNone(dialog.book_vs_tax())
        self.assertIn("whole years", dialog.notice.text())
        dialog.book_life.setText("5")
        dialog.book_salvage.setText("99999")
        self.assertIsNone(dialog.book_vs_tax())
        self.assertIn("salvage cannot exceed cost", dialog.notice.text())


class LeaseScreenDetailTests(Base):
    def setUp(self):
        super().setUp()
        services.save_new_lease(self.ws, _lease())

    def _accounts(self, dialog):
        income = next((identity for identity, _name, kind in entry_service.accounts(self.ws) if kind == "INCOME"), "")
        for role, account in (("right_of_use", self.ids["Equipment"]), ("liability", self.ids["Loans payable"]),
                              ("cash", self.ids["Operating bank"]), ("expense", self.expense),
                              ("gain", income), ("loss", self.expense)):
            at = dialog.accounts[role].findData(account)
            if at >= 0:
                dialog.accounts[role].setCurrentIndex(at)

    def test_schedule_shows_bank_links_tax_worksheet_and_terms(self):
        dialog = asset_tools.LeasesDialog(self.ws)
        self.assertEqual(dialog.table.columnCount(), 10)
        self.assertEqual(dialog.table.item(0, 8).text(), "")
        dialog.source.setText("bank-1")
        dialog.table.selectRow(0)
        self.assertTrue(dialog.record_payment())
        self.assertEqual(dialog.notice.text(), "Month 1's payment is recorded.")
        self.assertEqual(dialog.table.item(0, 7).text(), "2026-01-31")
        self.assertEqual(dialog.table.item(0, 9).text(), "bank-1")
        self.assertEqual(dialog.tax_table.rowCount(), 12)
        self.assertEqual([dialog.tax_table.item(0, c).text() for c in (0, 2, 3, 4)],
                         ["1", "1,000.00", "1,000.00", "0.00"])
        self.assertIn("ASC 842 operating lease", dialog.details.text())
        self.assertIn("lease-agreement", dialog.details.text())
        self.assertIn("Alex", dialog.details.text())
        self.assertEqual(dialog.activity_table.rowCount(), 2)
        self.assertEqual(dialog.activity_table.item(1, 0).text(), "Payment")
        self.assertEqual(dialog.activity_table.item(1, 3).text(), "bank-1")

    def test_preview_lists_journal_lines_before_posting(self):
        dialog = asset_tools.LeasesDialog(self.ws)
        self._accounts(dialog)
        text = dialog.preview("cost:1")
        self.assertIn("cost:1 on 2026-01-31", text)
        self.assertIn("Lease expense: Office and administration debit 1,000.00", text)
        self.assertIn("Lease liability: Loans payable credit 58.09", text)
        self.assertIn("Right-of-use asset: Equipment credit 941.91", text)
        self.assertIn("Not posted yet", text)
        self.assertEqual(dialog.preview_label.text(), text)
        dialog.accounts["right_of_use"].setCurrentIndex(dialog.accounts["right_of_use"].findData(self.expense))
        self.assertFalse(dialog.post_commencement())
        self.assertIn("Choose the right-of-use account", dialog.notice.text())
        self._accounts(dialog)
        dialog.table.selectRow(0)
        self.assertTrue(dialog.post_cost())
        self.assertEqual(dialog.notice.text(), "cost:1 is in the books.")
        self.assertIn("Already in the books", dialog.preview("cost:1"))
        self.assertTrue(dialog.preview_label.text().startswith("cost:1 on 2026-01-31"))

    def test_modify_remeasures_and_posts_once(self):
        dialog = asset_tools.LeasesDialog(self.ws)
        self._accounts(dialog)
        self.assertTrue(dialog.modify_lease({"effective_period": "6", "payment": "1200.00", "months": "6",
                                             "rate": "12", "source": "amend-1", "reason": "Bigger floor",
                                             "approved_by": "Alex"}))
        self.assertIn("Lease changed after month 6; new terms begin at month 7.", dialog.notice.text())
        self.assertIn("post remeasurement:6", dialog.notice.text())
        self.assertEqual(dialog.activity_table.rowCount(), 2)
        self.assertEqual(dialog.activity_table.item(1, 0).text(), "Modification")
        self.assertEqual(dialog.activity_table.item(1, 1).text(), "2026-07-01")
        self.assertIn("Bigger floor", dialog.activity_table.item(1, 4).text())
        self.assertEqual(dialog.tax_table.item(6, 3).text(), "1,200.00")
        self.assertTrue(dialog.post_remeasurement())
        self.assertEqual(dialog.notice.text(), "remeasurement:6 is in the books.")
        self.assertFalse(dialog.post_remeasurement())
        self.assertEqual(dialog.notice.text(), "No remeasurement journal to post.")
        self.assertTrue(dialog.preview("remeasurement:6").endswith("Already in the books."))
        # A modification after posted months is refused and leaves the lease unchanged.
        self.assertFalse(dialog.modify_lease({"effective_period": "3", "payment": "900.00", "months": "9",
                                              "rate": "6", "source": "late", "reason": "Too late",
                                              "approved_by": "Alex"}))
        self.assertTrue(dialog.notice.text().startswith("Not changed:"))
        self.assertEqual(len(services.list_leases(self.ws)[0].modifications), 1)

    def test_termination_stops_worksheet_and_posts_once(self):
        dialog = asset_tools.LeasesDialog(self.ws)
        self._accounts(dialog)
        self.assertTrue(dialog.terminate_lease({"after_period": "6", "penalty": "500.00", "source": "letter",
                                                "reason": "Moved"}))
        self.assertIn("Lease ended after month 6. Gain or loss -500.00.", dialog.notice.text())
        self.assertEqual(dialog.tax_table.rowCount(), 6)
        self.assertIn("Ended after month 6: Moved", dialog.details.text())
        last = dialog.activity_table.rowCount() - 1
        self.assertEqual(dialog.activity_table.item(last, 0).text(), "Termination")
        self.assertEqual(dialog.activity_table.item(last, 3).text(), "letter")
        self.assertTrue(dialog.post_termination())
        self.assertEqual(dialog.notice.text(), "termination is in the books.")
        self.assertFalse(dialog.post_termination())
        self.assertTrue(dialog.notice.text().startswith("Not done:"))
        self.assertFalse(dialog.terminate_lease({"after_period": "6", "penalty": "0", "source": "again",
                                                 "reason": "Again"}))
        self.assertTrue(dialog.notice.text().startswith("Not ended:"))

    def test_new_lease_values_and_classification_rules(self):
        dialog = asset_tools.LeasesDialog(self.ws)
        values = {"lease_id": "van", "commencement": "2026-02-01", "months": "3", "payment": "500.00",
                  "policy": "short_term_straight_line", "rate": "", "timing": "advance",
                  "source": "van lease", "approved_by": "Sam"}
        self.assertTrue(dialog.new_lease(values))
        self.assertEqual(dialog.notice.text(), "Saved.")
        self.assertEqual(dialog.lease.currentData(), "van")
        self.assertEqual(len(services.list_leases(self.ws)), 2)
        self.assertEqual(dialog.table.rowCount(), 3)
        self.assertIn("Short-term lease (straight-line rent)", dialog.details.text())
        self.assertFalse(dialog.new_lease(values))
        self.assertIn("already saved", dialog.notice.text())
        self.assertFalse(dialog.new_lease({**values, "lease_id": "bad", "commencement": "not-a-date"}))
        self.assertIn("YYYY-MM-DD", dialog.notice.text())
        self.assertIsNone(dialog.preview("commencement"))
        self.assertIn("Not previewed", dialog.preview_label.text())
        classify = asset_tools.LeaseClassificationDialog()
        classify.term_months.setText("60")
        classify.economic_life.setText("100")
        classify.pv.setText("500")
        classify.fair_value.setText("1000")
        classify.rule_reference.setText("Synthetic policy memo")
        classify.term_threshold.setText("0.75")
        classify.pv_threshold.setText("0.90")
        result = classify.classify()
        self.assertEqual(result.classification, "operating")
        self.assertEqual(classify.result.text(), "Operating lease under Synthetic policy memo. Criteria met: none. "
                                                  "Aera computes the operating lease schedule (ASC 842 operating) when you add it.")
        classify.pv.setText("950")
        self.assertEqual(classify.classify().classification, "finance")
        self.assertIn("does not compute finance lease accounting", classify.result.text())
        classify.fair_value.setText("not-a-number")
        self.assertIsNone(classify.classify())
        self.assertTrue(classify.result.text().startswith("Not classified:"))
        # Missing discount rate for an operating lease is refused and nothing is saved.
        self.assertFalse(dialog.new_lease({"lease_id": "bad-rate", "commencement": "2026-02-01", "months": "3",
                                           "payment": "500.00", "policy": "asc842_operating", "rate": "",
                                           "timing": "arrears", "source": "x", "approved_by": "y"}))
        self.assertIn("discount rate", dialog.notice.text())
        self.assertEqual(len(services.list_leases(self.ws)), 2)


if __name__ == "__main__":
    unittest.main()
