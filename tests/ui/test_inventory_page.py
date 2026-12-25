"""Inventory screen: account pickers, real posting, reconciliation and locked posted rows. Synthetic data."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from decimal import Decimal
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from PySide6.QtWidgets import QApplication

from aera.postings import read_postings
from aera.company_records import load_state
from aera.storage import CompanyStore
from aera.ui import inventory_service, sample_company, services
from aera.ui.inventory_page import InventoryPage
from aera.ui.shell import MainWindow
from tests.test_chart_accounts_controlled import ControlledLedgerEngine

APP = QApplication.instance() or QApplication([])


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="inventory-ui-")
        self.addCleanup(folder.cleanup)
        self.engine = ControlledLedgerEngine()
        self.win = MainWindow(Path(folder.name) / "config", engine=self.engine)
        self.addCleanup(self.win.close)
        self.ws = self.win.workspace = sample_company.create(Path(folder.name) / "T.aera", self.engine)
        chart = {a["name"]: a["account_id"] for a in services.read_accounts(self.ws)["chart"]["accounts"]}
        receipt = self.ws.service.create_account(
            self.ws.path, command_id=str(uuid4()), name="Inventory", account_type="ASSET",
            parent_id=chart["Assets"], code="1150",
            expected_generation=CompanyStore(self.ws.path).read().generation,
            actor="synthetic-test", approved=True)
        cogs = self.ws.service.create_account(
            self.ws.path, command_id=str(uuid4()), name="Cost of goods sold", account_type="EXPENSE",
            parent_id=chart["Expenses"], code="5110",
            expected_generation=CompanyStore(self.ws.path).read().generation,
            actor="synthetic-test", approved=True)
        self.ids = dict(chart, Inventory=receipt.native_transaction_id,
                        CostOfGoodsSold=cogs.native_transaction_id)
        self.mapping = {"inventory": self.ids["Inventory"], "cogs": self.ids["CostOfGoodsSold"],
                        "sales": self.ids["Sales"], "adjustment": self.ids["Office and administration"],
                        "payable": self.ids["Accounts payable"], "receivable": self.ids["Accounts receivable"],
                        "bank": self.ids["Operating bank"]}

    def page(self):
        page = InventoryPage(self.win)
        self.choose(page, self.mapping)
        self.assertTrue(page.save_accounts())
        self.assertEqual(page.notice.text(), "Posting accounts saved.")
        return page

    def choose(self, page, mapping):
        for role, account_id in mapping.items():
            combo = page.account_combos[role]
            index = combo.findData(account_id)
            self.assertGreaterEqual(index, 0, f"account {account_id} missing for {role}")
            combo.setCurrentIndex(index)

    def select(self, page, movement_id):
        for row in range(page.movements.rowCount()):
            cell = page.movements.item(row, 0)
            if cell and cell.text() == movement_id:
                page.movements.selectRow(row)
                return row
        raise AssertionError(f"movement {movement_id} not listed")

    def inventory_postings(self):
        """Saved postings that touch the Inventory account (the test company has other postings)."""
        return [posting for posting in read_postings(CompanyStore(self.ws.path))
                if any(account == self.ids["Inventory"] for account, _value in posting["splits"])]

    def stored(self):
        return load_state(CompanyStore(self.ws.path)).get("inventory") or {}


class InventoryPickerTests(Base):
    def test_account_pickers_offer_only_matching_accounts_and_remember_saved_ones(self):
        page = InventoryPage(self.win)
        self.assertEqual(page.account_combos["inventory"].currentData(), self.ids["Inventory"])
        self.assertEqual(page.account_combos["cogs"].currentData(), self.ids["CostOfGoodsSold"])
        self.assertEqual(page.account_combos["sales"].currentData(), self.ids["Sales"])
        self.assertEqual(page.account_combos["payable"].currentData(), self.ids["Accounts payable"])
        self.assertEqual(page.account_combos["receivable"].currentData(), self.ids["Accounts receivable"])
        offered = [page.account_combos["inventory"].itemData(i)
                   for i in range(page.account_combos["inventory"].count())]
        self.assertIn(self.ids["Inventory"], offered)
        self.assertNotIn(self.ids["Sales"], offered)
        self.assertNotIn(self.ids["Assets"], offered)
        self.choose(page, self.mapping)
        self.assertTrue(page.save_accounts())
        self.assertEqual(inventory_service.saved_accounts(self.ws), self.mapping)
        again = InventoryPage(self.win)
        for role, account_id in self.mapping.items():
            self.assertEqual(again.account_combos[role].currentData(), account_id, role)

    def test_method_can_be_saved_before_posting_and_is_locked_after(self):
        page = self.page()
        page.method.setCurrentIndex(page.method.findData("lifo"))
        self.assertTrue(page.save_method())
        self.assertEqual(page.notice.text(), "Costing method saved.")
        self.assertEqual(InventoryPage(self.win).method.currentData(), "lifo")
        page.method.setCurrentIndex(page.method.findData("fifo"))
        self.assertTrue(page.save_method())
        self.select(page, "M1")
        page.post_selected()
        self.assertTrue(page.notice.text().startswith("Posted M1"), page.notice.text())
        page.method.setCurrentIndex(page.method.findData("weighted_average"))
        self.assertFalse(page.save_method())
        self.assertIn("cannot change after movements are posted", page.notice.text())
        self.assertEqual(page.method.currentData(), "fifo")
        self.assertEqual(self.stored()["method"], "fifo")


class InventoryPostingScreenTests(Base):
    def test_posting_selected_movements_shows_posted_ledger_and_reconciliation(self):
        page = self.page()
        self.assertEqual(page.posted.rowCount(), 0)
        self.assertIn("No inventory postings yet", page.reconciliation.text())
        self.select(page, "M3")
        page.unit_price.setText("25.00")
        page.post_selected()
        self.assertIn("Post the earlier movement M1", page.notice.text())
        self.assertEqual(page.posted.rowCount(), 0)
        self.assertEqual(self.inventory_postings(), [])
        self.assertEqual(page.movements.item(self.select(page, "M3"), 7).text(), "not posted")

        m1 = self.select(page, "M1")
        page.post_selected()
        self.assertTrue(page.notice.text().startswith("Posted M1 to the ledger:"), page.notice.text())
        self.assertEqual(page.movements.item(m1, 7).text(), "posted native " +
                         self.stored()["post_links"][0]["native_transaction_id"])
        self.assertEqual(page.posted.rowCount(), 1)
        self.assertIn("Ties out", page.reconciliation.text())
        self.assertIn("inventory asset ledger 130.00 vs costed posted movements 130.00", page.reconciliation.text())
        self.assertIn("difference 0.00", page.reconciliation.text())

        page.unit_price.setText("")  # leftover sale text is ignored for non-sale movements
        self.select(page, "M2")
        page.post_selected()
        self.assertTrue(page.notice.text().startswith("Posted M2"), page.notice.text())
        self.assertEqual(page.posted.rowCount(), 2)

        m3 = self.select(page, "M3")
        page.unit_price.setText("25.00")
        page.settlement.setCurrentIndex(page.settlement.findData("credit"))
        page.post_selected()
        self.assertTrue(page.notice.text().startswith("Posted M3 to the ledger:"), page.notice.text())
        self.assertEqual(page.movements.item(m3, 7).text().split()[0:2], ["posted", "native"])
        self.assertEqual(page.posted.rowCount(), 3)
        self.assertEqual([page.posted.item(row, 0).text() for row in range(3)], ["M1", "M2", "M3"])
        self.assertEqual([page.posted.item(2, column).text() for column in (1, 2, 3, 5, 6, 7)],
                         ["WIDGET", "sale", "posted native", "-130.00", "130.00", "250.00"])
        self.assertIn("inventory asset ledger 150.00 vs costed posted movements 150.00", page.reconciliation.text())
        self.assertIn("COGS ledger 130.00 vs costed posted sales 130.00", page.reconciliation.text())

        postings = self.inventory_postings()
        self.assertEqual(len(postings), 3)
        balances = {}
        for posting in postings:
            for account, value in posting["splits"]:
                balances[account] = balances.get(account, Decimal("0.00")) + Decimal(str(value))
        self.assertEqual(balances[self.ids["Inventory"]], Decimal("150.00"))
        self.assertEqual(balances[self.ids["Accounts payable"]], Decimal("-280.00"))
        self.assertEqual(balances[self.ids["Accounts receivable"]], Decimal("250.00"))
        self.assertEqual(balances[self.ids["Sales"]], Decimal("-250.00"))
        self.assertEqual(balances[self.ids["CostOfGoodsSold"]], Decimal("130.00"))
        # Retrying the same selected sale returns the same link and adds nothing.
        page.post_selected()
        self.assertEqual(page.notice.text(), "Posted M3 to the ledger: " +
                         self.stored()["post_links"][2]["native_transaction_id"] + ".")
        self.assertEqual(len(self.inventory_postings()), 3)
        page.refresh()
        self.assertEqual(page.posted.rowCount(), 3)
        self.assertIn("Ties out", page.reconciliation.text())

    def test_void_last_posted_movement_from_the_screen(self):
        page = self.page()
        self.select(page, "M1")
        page.post_selected()
        self.select(page, "M2")
        page.post_selected()
        self.select(page, "M3")
        page.unit_price.setText("25.00")
        page.settlement.setCurrentIndex(page.settlement.findData("credit"))
        page.post_selected()
        self.assertEqual(len(self.inventory_postings()), 3)
        self.assertIn("Ties out", page.reconciliation.text())

        # M2 has a later posted movement (M3), so it cannot be voided yet.
        self.select(page, "M2")
        page.void_date.setText("2026-07-01")
        page.void_reason.setText("Wrong week")
        page.void_selected()
        self.assertIn("Void the later posted movement M3 first", page.notice.text())
        self.assertEqual(len(self.inventory_postings()), 3)

        self.select(page, "M3")
        page.void_date.setText("2026-07-01")
        page.void_reason.setText("Customer cancelled")
        page.void_selected()
        self.assertTrue(page.notice.text().startswith("Voided M3 with reversing entry"), page.notice.text())
        self.assertEqual(page.posted.rowCount(), 3)
        self.assertEqual(page.posted.item(2, 3).text().split()[0:2], ["voided", "native"])
        self.assertEqual(page.posted.item(2, 8).text(), "2026-07-01")
        self.assertEqual(page.movements.item(self.select(page, "M3"), 7).text().split()[0:2],
                         ["voided", "native"])
        self.assertIn("Ties out", page.reconciliation.text())
        self.assertIn("inventory asset ledger 280.00 vs costed posted movements 280.00",
                      page.reconciliation.text())
        self.assertIn("COGS ledger 0.00 vs costed posted sales 0.00", page.reconciliation.text())
        postings = [p for p in read_postings(CompanyStore(self.ws.path))
                    if p["description"].startswith("Void inventory M3")]
        self.assertEqual(len(postings), 1)
        self.assertEqual(postings[0]["posted_on"], "2026-07-01")
        # A voided movement is locked and cannot be posted again.
        self.select(page, "M3")
        page.unit_price.setText("25.00")
        page.post_selected()
        self.assertIn("voided and cannot be posted again", page.notice.text())
        self.assertEqual(len(self.inventory_postings()), 4)  # three originals plus one reversal

    def test_posted_movement_cannot_be_changed_or_removed_from_the_table(self):
        page = self.page()
        row = self.select(page, "M1")
        page.post_selected()
        self.assertTrue(page.notice.text().startswith("Posted M1"), page.notice.text())
        page.movements.item(row, 4).setText("99")
        self.assertFalse(page.save())
        self.assertIn("Not saved", page.notice.text())
        self.assertIn("posted to the ledger and cannot be changed", page.notice.text())
        saved = self.stored()["movements"]
        self.assertEqual(next(m for m in saved if m["movement_id"] == "M1")["quantity"], "10")
        page.refresh()
        row = self.select(page, "M1")
        self.assertEqual(page.movements.item(row, 4).text(), "10")
        self.assertTrue(page.movements.item(row, 7).text().startswith("posted native "))

    def test_calculate_and_missing_inputs(self):
        page = self.page()
        self.assertEqual(page.warning.objectName(), "warning")
        self.assertIn("Nonposting estimate", page.warning.text())
        page.calculate()
        self.assertEqual([page.results.item(r, 1).text() for r in range(3)], ["130.00", "150.00", "140.00"])
        self.assertEqual(page.posted.rowCount(), 0)
        self.assertEqual(self.inventory_postings(), [])
        # No movement selected yet on a fresh screen: nothing is posted.
        page.movements.setCurrentCell(-1, -1)
        page.movements.clearSelection()
        page.post_selected()
        self.assertIn("Select a saved movement to post", page.notice.text())
        self.assertEqual(self.inventory_postings(), [])

    def test_missing_sale_price_and_missing_account_are_explained(self):
        page = self.page()
        self.select(page, "M1")
        page.post_selected()
        self.assertTrue(page.notice.text().startswith("Posted M1"), page.notice.text())
        self.select(page, "M2")  # purchase; posting it is not needed before M3? M2 is earlier than M3, post it too.
        page.post_selected()
        self.assertTrue(page.notice.text().startswith("Posted M2"), page.notice.text())
        self.select(page, "M3")
        page.unit_price.setText("")
        page.post_selected()
        self.assertIn("A sale needs a unit price", page.notice.text())
        self.assertEqual(len(self.inventory_postings()), 2)
        page.account_combos["inventory"].setCurrentIndex(0)
        page.unit_price.setText("25.00")
        page.post_selected()
        self.assertIn("Inventory asset", page.notice.text())
        self.assertEqual(len(self.inventory_postings()), 2)

    def test_posting_without_engine_is_refused_and_estimates_still_work(self):
        self.win.workspace = services.open_company(self.ws.path, None)
        page = InventoryPage(self.win)
        self.assertIn("Posting needs the GnuCash engine", page.posting_hint.text())
        page.calculate()
        self.assertEqual([page.results.item(r, 1).text() for r in range(3)], ["130.00", "150.00", "140.00"])
        self.select(page, "M1")
        page.post_selected()
        self.assertIn("GnuCash engine", page.notice.text())
        self.assertEqual(self.inventory_postings(), [])
        self.assertEqual(page.posted.rowCount(), 0)


if __name__ == "__main__":
    unittest.main()
