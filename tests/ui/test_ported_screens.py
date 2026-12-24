"""Inventory, and bank rules / recurring, screens over the ported calculators."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera.ui import sample_company, services
from aera.ui.inventory_page import InventoryPage
from aera.ui.rules_page import RulesPage
from aera.ui.shell import MainWindow
from tests.test_chart_accounts_controlled import ControlledLedgerEngine

APP = QApplication.instance() or QApplication([])


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.window = MainWindow(Path(folder.name) / "config", engine=ControlledLedgerEngine())
        self.addCleanup(self.window.close)
        self.window.workspace = sample_company.create(Path(folder.name) / "T.aera", ControlledLedgerEngine())


def column(table, index):
    return [table.item(row, index).text() for row in range(table.rowCount())]


class InventoryScreenTests(Base):
    def test_the_test_company_stock_is_costed_three_ways(self):
        page = InventoryPage(self.window)
        page.calculate()
        self.assertEqual(column(page.results, 0), ["fifo", "lifo", "weighted_average"])
        self.assertEqual(column(page.results, 1), ["130.00", "150.00", "140.00"])

    def test_saved_rows_survive_and_bad_rows_save_nothing(self):
        page = InventoryPage(self.window)
        count = page.movements.rowCount()
        page.add_movement(["M9", "WIDGET", "2026-11-01", "sale", "1", "", ""])
        page.save()
        self.assertEqual(InventoryPage(self.window).movements.rowCount(), count + 1)
        page.add_movement(["M10", "WIDGET", "nonsense", "sale", "1", "", ""])
        page.save()
        self.assertIn("Not saved", page.notice.text())
        self.assertEqual(InventoryPage(self.window).movements.rowCount(), count + 1)

    def test_selling_more_than_is_on_hand_is_explained(self):
        page = InventoryPage(self.window)
        page.add_movement(["M9", "WIDGET", "2026-11-01", "sale", "999", "", ""])
        page.calculate()
        self.assertEqual(page.results.rowCount(), 0)
        self.assertIn("on hand", page.notice.text())


class RulesScreenTests(Base):
    def test_suggestions_come_from_rules_and_accepting_one_categorises_the_line(self):
        page = RulesPage(self.window)
        self.assertIn("Fuel", " ".join(column(page.suggestions, 1)))
        row = next(r for r in range(page.suggestions.rowCount()) if "Fuel" in page.suggestions.item(r, 1).text())
        self.assertNotEqual(page.suggestions.item(row, 3).text(), "")
        self.assertRegex(page.suggestions.item(row, 5).text(), r"^(rule|\d+%)$")
        page.suggestions.selectRow(row)
        page.accept_selected()
        lines = services.banking_state(self.window.workspace)["book"]["lines"]
        self.assertTrue(next(l for l in lines if "Fuel" in l["description"])["category_account_id"])

    def test_a_suggestion_from_past_lines_says_how_sure_it_is(self):
        from aera.ui import rules_service
        ws = self.window.workspace
        types, _names, _cash = services.company_types(ws)
        expense = sorted(a for a in types if types[a] == "EXPENSE")[0]
        first = next(s for s in rules_service.review(ws)[0] if s[2] == "Monthly software subscription")
        services.bank_categorise(ws, first[0], expense)
        later = [s for s in rules_service.review(ws)[0] if s[2] == "Monthly software subscription"]
        # Two lines left; each is suggested from the one categorised line with the same description.
        self.assertEqual(len(later), 2)
        for line in later:
            self.assertEqual(line[4], expense)
            self.assertRegex(line[6], r"^\d+%$")
            self.assertGreater(int(line[6][:-1]), 0)

    def test_a_new_rule_is_saved_and_used(self):
        page = RulesPage(self.window)
        page.text.setText("Bakery")
        page.account.setCurrentIndex(0)
        page.add_rule()
        self.assertEqual(RulesPage(self.window).rules.rowCount(), 2)

    def test_monthly_payments_are_listed_as_recurring(self):
        page = RulesPage(self.window)
        self.assertIn("monthly", column(page.recurring, 1))

    def test_both_screens_are_in_the_navigation(self):
        for key in ("inventory", "rules"):
            self.window.open_page(key)
            self.assertIn(key, self.window.pages)
