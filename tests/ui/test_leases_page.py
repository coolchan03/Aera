import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera.ui.leases_page import LeaseDialog, LeasesPage, RuleDialog
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])


def rule_fields(**overrides):
    base = {"rule_reference": "Owner policy ref 1 (synthetic)", "term_fraction_threshold": "0.75",
            "pv_fraction_threshold": "0.9", "note": "synthetic"}
    base.update(overrides)
    return base


def lease_fields(rule_id, **overrides):
    base = {"name": "Synthetic copier lease", "lessor": "Synthetic Leasing", "start_date": "2026-01-01",
            "term_months": "60", "economic_life_months": "60", "pv_of_payments": "900.00",
            "fair_value": "1000.00", "monthly_payment": "20.00", "transfers_ownership": False,
            "purchase_option_reasonably_certain": False, "rule_id": rule_id, "note": ""}
    base.update(overrides)
    return base


class LeasesPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def _page(self):
        self.win.load_demo_company()
        return LeasesPage(self.win)

    def test_no_company_message(self):
        page = LeasesPage(self.win)
        self.assertIn("No company is open", page.notice.text())

    def test_add_rule_and_lease_shows_classification(self):
        page = self._page()
        rule = page.do_add_rule(rule_fields())
        self.assertIsNotNone(rule)
        self.assertEqual(page.rules_table.rowCount(), 1)
        self.assertEqual(page.rules_table.item(0, 0).text(), "Owner policy ref 1 (synthetic)")
        lease = page.do_add_lease(lease_fields(rule["rule_id"]))
        self.assertIsNotNone(lease)
        self.assertEqual(page.leases_table.rowCount(), 1)
        self.assertEqual(page.leases_table.item(0, 10).text(), "finance")
        self.assertEqual(page.leases_table.item(0, 11).text(), "term, present_value")
        self.assertIn("finance", page.notice.text())
        self.assertIn("Owner policy ref 1", page.notice.text())
        self.assertIn("Nothing was posted", page.notice.text())

    def test_operating_lease_and_classify(self):
        page = self._page()
        rule = page.do_add_rule(rule_fields())
        lease = page.do_add_lease(lease_fields(rule["rule_id"], name="Synthetic short lease", term_months="12",
                                               pv_of_payments="100.00"))
        self.assertEqual(page.leases_table.item(0, 10).text(), "operating")
        result = page.do_classify(lease["lease_id"])
        self.assertEqual(result["classification"], "operating")
        self.assertEqual(result["criteria_met"], ())

    def test_update_remove_and_rule_in_use(self):
        page = self._page()
        rule = page.do_add_rule(rule_fields())
        lease = page.do_add_lease(lease_fields(rule["rule_id"]))
        self.assertFalse(page.do_remove_rule(rule["rule_id"]))
        self.assertIn("used by saved leases", page.notice.text())
        updated = page.do_update_lease(lease["lease_id"], lease_fields(rule["rule_id"], name="Renamed",
                                                                       transfers_ownership=True))
        self.assertIsNotNone(updated)
        self.assertEqual(page.leases_table.item(0, 0).text(), "Renamed")
        self.assertEqual(page.leases_table.item(0, 10).text(), "finance")
        self.assertTrue(page.do_remove_lease(lease["lease_id"]))
        self.assertTrue(page.do_remove_rule(rule["rule_id"]))
        self.assertEqual(page.leases_table.rowCount(), 0)
        self.assertEqual(page.rules_table.rowCount(), 0)

    def test_refusals_show_notice_and_save_nothing(self):
        page = self._page()
        self.assertIsNone(page.do_add_rule(rule_fields(rule_reference="")))
        self.assertEqual(page.rules_table.rowCount(), 0)
        self.assertIsNone(page.do_add_rule(rule_fields(term_fraction_threshold="1")))
        self.assertEqual(page.rules_table.rowCount(), 0)
        self.assertIsNone(page.do_add_lease(lease_fields("missing")))
        self.assertIn("rule", page.notice.text().lower())
        rule = page.do_add_rule(rule_fields())
        self.assertIsNone(page.do_add_lease(lease_fields(rule["rule_id"], fair_value="0")))
        self.assertEqual(page.leases_table.rowCount(), 0)
        self.assertFalse(page.do_remove_lease("missing"))

    def test_dialogs_read_values(self):
        rule_dialog = RuleDialog()
        rule_dialog.reference.setText("Ref")
        rule_dialog.term.setText("0.75")
        rule_dialog.pv.setText("0.9")
        self.assertEqual(rule_dialog.values()["rule_reference"], "Ref")
        rules = [{"rule_id": "r1", "rule_reference": "Ref", "term_fraction_threshold": "0.75",
                  "pv_fraction_threshold": "0.9", "note": ""}]
        lease_dialog = LeaseDialog(rules, None)
        lease_dialog.name.setText("Synthetic")
        lease_dialog.term.setText("60")
        lease_dialog.life.setText("60")
        lease_dialog.pv.setText("900.00")
        lease_dialog.fair.setText("1000.00")
        dialog_values = lease_dialog.values()
        self.assertEqual(dialog_values["rule_id"], "r1")
        self.assertEqual(dialog_values["monthly_payment"], "0.00")


if __name__ == "__main__":
    unittest.main()
