"""Inventory posting service tests. Controlled ledger double only; native GnuCash is not tested here."""
from datetime import date
from decimal import Decimal
from pathlib import Path
import json
import tempfile
import unittest
from uuid import uuid4

from aera import inventory, inventory_posting
from aera import inventory_posting as ip
from aera.company import CompanyService
from aera.company_records import load_state, update_group
from aera.inventory import InventoryItem, Movement
from aera.postings import read_postings
from aera.storage import CompanyStore
from aera.ui import inventory_service, services
from tests.test_chart_accounts_controlled import ControlledLedgerEngine


def movement(movement_id, day, kind, quantity, unit_cost=None, item_id="WIDGET", note=""):
    return Movement(movement_id, item_id, date(2026, 1, day), kind, quantity, unit_cost, note)


def totals_for(postings, account_id):
    total = Decimal("0.00")
    for posting in postings:
        for account, value in posting["splits"]:
            if account == account_id:
                total += Decimal(str(value))
    return f"{total.quantize(Decimal('0.01')):.2f}"


def native_posting_count(store):
    return len(json.loads(store.read().native_payload).get("postings", []))


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="inventory-posting-")
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.engine = ControlledLedgerEngine()
        self.path = self.folder / "Stock.aera"
        self.service = CompanyService(self.engine)
        self.service.create(self.path, name="Synthetic stock")
        self.ws = services.open_company(self.path, self.engine)
        chart = {a["name"]: a["account_id"] for a in services.read_accounts(self.ws)["chart"]["accounts"]}
        receipt = self.service.create_account(
            self.path, command_id=str(uuid4()), name="Inventory", account_type="ASSET",
            parent_id=chart["Assets"], code="1150", expected_generation=CompanyStore(self.path).read().generation,
            actor="synthetic-test", approved=True)
        self.inventory_account = receipt.native_transaction_id
        self.accounts = {
            "inventory": self.inventory_account, "cogs": chart["Operating expenses"], "sales": chart["Sales"],
            "adjustment": chart["Office and administration"], "payable": chart["Accounts payable"],
            "receivable": chart["Accounts receivable"], "bank": chart["Operating bank"],
        }
        self.chart = chart
        inventory_service.save_accounts(self.ws, self.accounts)
        self.item = InventoryItem("WIDGET", "Test widget")

    def save(self, movements, items=None):
        inventory_service.save_records(self.ws, items or [self.item], movements)

    def postings(self):
        return read_postings(CompanyStore(self.path))

    def stored(self):
        return load_state(CompanyStore(self.path)).get("inventory") or {}


class PurchaseAndSaleTests(Base):
    def test_purchase_then_sale_posts_balanced_entries_and_reconciles(self):
        self.save([movement("M1", 5, "purchase", "10", "13.00"),
                   movement("M2", 10, "purchase", "10", "15.00"),
                   movement("M3", 15, "sale", "10")])
        self.assertEqual(inventory_service.reconcile(self.ws)["posted_movements"], 0)
        with self.assertRaises(ip.InventoryPostingError) as raised:
            inventory_service.post_movement(self.ws, "M3", unit_price="25.00")
        self.assertIn("Post the earlier movement M1", str(raised.exception))
        self.assertEqual(self.postings(), [])

        first = inventory_service.post_movement(self.ws, "M1")
        self.assertEqual((first["method"], first["settlement"], first["inventory_change"], first["cogs"],
                          first["revenue"]), ("fifo", "payable", "130.00", "0.00", "0.00"))
        second = inventory_service.post_movement(self.ws, "M2")
        self.assertEqual(second["inventory_change"], "150.00")
        third = inventory_service.post_movement(self.ws, "M3", unit_price="25.00")
        self.assertEqual((third["inventory_change"], third["cogs"], third["revenue"]),
                         ("-130.00", "130.00", "250.00"))
        self.assertTrue(first["native_transaction_id"])
        self.assertEqual(len({first["native_transaction_id"], second["native_transaction_id"],
                              third["native_transaction_id"]}), 3)

        postings = self.postings()
        self.assertEqual(len(postings), 3)
        for posting in postings:
            self.assertEqual(sum(Decimal(str(value)) for _account, value in posting["splits"]), 0)
        self.assertEqual([(account, value) for account, value in postings[0]["splits"]],
                         [(self.inventory_account, "130.00"), (self.accounts["payable"], "-130.00")])
        self.assertEqual([(account, value) for account, value in postings[2]["splits"]],
                         [(self.accounts["receivable"], "250.00"), (self.accounts["sales"], "-250.00"),
                          (self.accounts["cogs"], "130.00"), (self.inventory_account, "-130.00")])
        # Ledger balances straight from the saved postings.
        self.assertEqual(totals_for(postings, self.inventory_account), "150.00")
        self.assertEqual(totals_for(postings, self.accounts["payable"]), "-280.00")
        self.assertEqual(totals_for(postings, self.accounts["receivable"]), "250.00")
        self.assertEqual(totals_for(postings, self.accounts["sales"]), "-250.00")
        self.assertEqual(totals_for(postings, self.accounts["cogs"]), "130.00")

        report = inventory_service.reconcile(self.ws)
        self.assertEqual(report["inventory_ledger"], "150.00")
        self.assertEqual(report["inventory_expected"], "150.00")
        self.assertEqual(report["inventory_difference"], "0.00")
        self.assertEqual(report["cogs_ledger"], "130.00")
        self.assertEqual(report["cogs_expected"], "130.00")
        self.assertEqual(report["cogs_difference"], "0.00")
        self.assertTrue(report["reconciled"])
        self.assertEqual(report["posted_movements"], 3)

        ledger = inventory_service.item_ledger(self.ws)
        self.assertEqual([(row["movement_id"], row["on_hand"], row["posted"]) for row in ledger],
                         [("M1", "10", True), ("M2", "20", True), ("M3", "10", True)])
        self.assertEqual(ledger[-1]["inventory_change"], "-130.00")
        self.assertEqual(ledger[-1]["revenue"], "250.00")
        self.assertEqual(inventory.cost_flow([self.item], [movement("M1", 5, "purchase", "10", "13.00"),
                                                           movement("M2", 10, "purchase", "10", "15.00"),
                                                           movement("M3", 15, "sale", "10")], "fifo").ending_value, 150)

    def test_retry_reopen_and_lost_link_never_post_twice(self):
        self.save([movement("M1", 5, "purchase", "5", "10.00"), movement("M2", 6, "sale", "2")])
        inventory_service.post_movement(self.ws, "M1")
        link = inventory_service.post_movement(self.ws, "M2", unit_price="20.00")
        store = CompanyStore(self.path)
        self.assertEqual((len(self.postings()), native_posting_count(store)), (2, 2))

        again = inventory_service.post_movement(self.ws, "M2", unit_price="20.00")
        self.assertEqual(again, link)
        self.assertEqual((len(self.postings()), native_posting_count(store)), (2, 2))
        with self.assertRaises(ip.InventoryPostingError) as raised:
            inventory_service.post_movement(self.ws, "M2", unit_price="21.00")
        self.assertIn("already posted", str(raised.exception))
        self.assertEqual(len(self.postings()), 2)

        # Reopen the company file: nothing is posted again and reconciliation still ties.
        reopened = services.open_company(self.path, self.engine)
        self.assertEqual(inventory_service.post_movement(reopened, "M2", unit_price="20.00"), link)
        self.assertEqual((len(self.postings()), native_posting_count(CompanyStore(self.path))), (2, 2))
        report = inventory_service.reconcile(reopened)
        self.assertEqual((report["inventory_ledger"], report["inventory_expected"], report["reconciled"]),
                         ("30.00", "30.00", True))
        self.assertEqual(report["cogs_ledger"], "20.00")
        self.assertEqual(self.stored()["method"], "fifo")
        self.assertEqual(self.stored()["accounts"], self.accounts)

        # Saving items and movements again keeps the posting settings and links.
        self.save([movement("M1", 5, "purchase", "5", "10.00"), movement("M2", 6, "sale", "2")])
        self.assertEqual(len(self.stored()["post_links"]), 2)
        self.assertEqual(self.stored()["accounts"], self.accounts)

        # Simulate a crash after native publish but before the link was saved: retry repairs it once.
        def drop_link(current):
            data = dict(current)
            data["post_links"] = [row for row in data.get("post_links", []) if row["movement_id"] != "M2"]
            return data, None

        update_group(CompanyStore(self.path), "inventory", dict, drop_link)
        repaired = inventory_service.post_movement(reopened, "M2", unit_price="20.00")
        self.assertEqual(repaired, link)
        self.assertEqual((len(self.postings()), native_posting_count(CompanyStore(self.path))), (2, 2))

    def test_all_three_methods_tie_out_to_the_ledger(self):
        textbook = [movement("M1", 5, "purchase", "100", "10.00"),
                    movement("M2", 10, "purchase", "200", "11.00"),
                    movement("M3", 15, "sale", "150"),
                    movement("M4", 20, "purchase", "100", "12.00"),
                    movement("M5", 25, "sale", "150")]
        expected = {"fifo": ("3200.00", "1200.00"), "lifo": ("3400.00", "1000.00"),
                    "weighted_average": ("3280.00", "1120.00")}
        for method, (cogs, ending) in expected.items():
            with self.subTest(method=method):
                folder = tempfile.TemporaryDirectory(prefix="inventory-method-")
                self.addCleanup(folder.cleanup)
                engine = ControlledLedgerEngine()
                path = Path(folder.name) / "Method.aera"
                service = CompanyService(engine)
                service.create(path, name="Synthetic method")
                ws = services.open_company(path, engine)
                chart = {a["name"]: a["account_id"] for a in services.read_accounts(ws)["chart"]["accounts"]}
                created = service.create_account(
                    path, command_id=str(uuid4()), name="Inventory", account_type="ASSET",
                    parent_id=chart["Assets"], code="1150",
                    expected_generation=CompanyStore(path).read().generation, actor="synthetic-test", approved=True)
                mapping = {"inventory": created.native_transaction_id, "cogs": chart["Operating expenses"],
                           "sales": chart["Sales"], "payable": chart["Accounts payable"],
                           "receivable": chart["Accounts receivable"]}
                inventory_service.save_accounts(ws, mapping)
                inventory_service.save_method(ws, method)
                inventory_service.save_records(ws, [self.item], textbook)
                for row in textbook:
                    price = "20.00" if row.kind == "sale" else None
                    inventory_service.post_movement(ws, row.movement_id, unit_price=price)
                report = inventory_service.reconcile(ws)
                self.assertEqual((report["method"], report["inventory_ledger"], report["cogs_ledger"]),
                                 (method, ending, cogs))
                self.assertEqual(report["inventory_expected"], ending)
                self.assertEqual(report["cogs_expected"], cogs)
                self.assertTrue(report["reconciled"], report)


class AdjustmentsAndReturnsTests(Base):
    def test_adjustments_returns_and_cash_sale_use_the_right_accounts(self):
        self.save([movement("M1", 2, "purchase", "10", "10.00"),
                   movement("M2", 3, "adjustment_in", "2", "10.00"),
                   movement("M3", 4, "adjustment_out", "1"),
                   movement("M4", 5, "sale", "3"),
                   movement("M5", 6, "adjustment_out", "2", note="Return to vendor")])
        inventory_service.post_movement(self.ws, "M1")
        inventory_service.post_movement(self.ws, "M2")
        inventory_service.post_movement(self.ws, "M3")
        inventory_service.post_movement(self.ws, "M4", unit_price="15.00", settlement="bank")
        returned = inventory_service.post_movement(self.ws, "M5", settlement="payable")
        self.assertEqual((returned["settlement"], returned["inventory_change"]), ("payable", "-20.00"))

        postings = self.postings()
        self.assertEqual(len(postings), 5)
        self.assertEqual([(account, value) for account, value in postings[1]["splits"]],
                         [(self.inventory_account, "20.00"), (self.accounts["adjustment"], "-20.00")])
        self.assertEqual([(account, value) for account, value in postings[2]["splits"]],
                         [(self.accounts["adjustment"], "10.00"), (self.inventory_account, "-10.00")])
        self.assertEqual([(account, value) for account, value in postings[3]["splits"]],
                         [(self.accounts["bank"], "45.00"), (self.accounts["sales"], "-45.00"),
                          (self.accounts["cogs"], "30.00"), (self.inventory_account, "-30.00")])
        self.assertEqual([(account, value) for account, value in postings[4]["splits"]],
                         [(self.accounts["payable"], "20.00"), (self.inventory_account, "-20.00")])
        self.assertEqual(totals_for(postings, self.inventory_account), "60.00")
        self.assertEqual(totals_for(postings, self.accounts["cogs"]), "30.00")
        self.assertEqual(totals_for(postings, self.accounts["bank"]), "45.00")
        self.assertEqual(totals_for(postings, self.accounts["payable"]), "-80.00")
        report = inventory_service.reconcile(self.ws)
        self.assertEqual((report["inventory_ledger"], report["cogs_ledger"], report["reconciled"]),
                         ("60.00", "30.00", True))
        ledger = inventory_service.item_ledger(self.ws)
        self.assertEqual(ledger[-1]["on_hand"], "6")

    def test_weighted_average_sale_costs_tie_out_to_cents(self):
        inventory_service.save_method(self.ws, "weighted_average")
        self.save([movement("M1", 1, "purchase", "1", "10.00"),
                   movement("M2", 1, "purchase", "2", "10.01"),
                   movement("M3", 2, "sale", "1"), movement("M4", 3, "sale", "1")])
        links = [inventory_service.post_movement(self.ws, "M1"), inventory_service.post_movement(self.ws, "M2")]
        self.assertEqual([link["inventory_change"] for link in links], ["10.00", "20.02"])
        sale_one = inventory_service.post_movement(self.ws, "M3", unit_price="5.00")
        sale_two = inventory_service.post_movement(self.ws, "M4", unit_price="5.00")
        self.assertEqual((sale_one["inventory_change"], sale_one["cogs"]), ("-10.01", "10.01"))
        self.assertEqual((sale_two["inventory_change"], sale_two["cogs"]), ("-10.00", "10.00"))
        report = inventory_service.reconcile(self.ws)
        self.assertEqual((report["inventory_ledger"], report["inventory_expected"]), ("10.01", "10.01"))
        self.assertEqual((report["cogs_ledger"], report["cogs_expected"]), ("20.01", "20.01"))
        self.assertTrue(report["reconciled"])


class LockAndErrorTests(Base):
    def test_posted_records_and_method_are_locked_but_later_movements_are_allowed(self):
        self.save([movement("M1", 5, "purchase", "10", "13.00"),
                   movement("M2", 10, "purchase", "10", "15.00"),
                   movement("M3", 15, "sale", "10")])
        for movement_id, price in (("M1", None), ("M2", None), ("M3", "25.00")):
            inventory_service.post_movement(self.ws, movement_id, unit_price=price)
        before = self.path.read_bytes()

        with self.assertRaises(ValueError) as raised:
            self.save([movement("M1", 5, "purchase", "99", "13.00"),
                       movement("M2", 10, "purchase", "10", "15.00"), movement("M3", 15, "sale", "10")])
        self.assertIn("posted", str(raised.exception))
        with self.assertRaises(ValueError) as raised:
            self.save([movement("M1", 5, "purchase", "10", "13.00"),
                       movement("M2", 10, "purchase", "10", "15.00")])
        self.assertIn("cannot be removed", str(raised.exception))
        with self.assertRaises(ValueError) as raised:
            self.save([movement("M1", 5, "purchase", "10", "13.00"),
                       movement("M2", 10, "purchase", "10", "15.00"),
                       movement("M3", 15, "sale", "10"), movement("M0", 1, "purchase", "1", "5.00")])
        self.assertIn("after the last posted movement", str(raised.exception))
        self.assertEqual(self.path.read_bytes(), before)

        other = InventoryItem("OTHER", "Other item")
        with self.assertRaises(ValueError) as raised:
            self.save([movement("M1", 5, "purchase", "10", "13.00"),
                       movement("M2", 10, "purchase", "10", "15.00"),
                       movement("M3", 15, "sale", "10")], [InventoryItem("WIDGET", "Renamed"), other])
        self.assertEqual(self.path.read_bytes(), before)
        self.assertIn("cannot be changed", str(raised.exception))

        with self.assertRaises(ip.InventoryPostingError) as raised:
            inventory_service.save_method(self.ws, "lifo")
        self.assertIn("cannot change after movements are posted", str(raised.exception))
        inventory_service.save_method(self.ws, "fifo")

        # A later-dated movement for an already posted item is allowed, then posted and reconciled.
        self.save([movement("M1", 5, "purchase", "10", "13.00"),
                   movement("M2", 10, "purchase", "10", "15.00"),
                   movement("M3", 15, "sale", "10"), movement("M4", 28, "purchase", "5", "20.00")])
        self.assertTrue(inventory_service.reconcile(self.ws)["reconciled"])
        posted = inventory_service.post_movement(self.ws, "M4")
        self.assertEqual(posted["inventory_change"], "100.00")
        report = inventory_service.reconcile(self.ws)
        self.assertEqual((report["inventory_ledger"], report["inventory_expected"], report["reconciled"]),
                         ("250.00", "250.00", True))

    def test_bad_postings_are_refused_and_nothing_is_written(self):
        self.save([movement("M1", 5, "purchase", "5", "10.00"), movement("M2", 6, "sale", "2")])
        with self.assertRaises(ip.InventoryPostingError) as raised:
            inventory_service.post_movement(self.ws, "M1", unit_price="5.00")
        self.assertIn("applies only to a sale", str(raised.exception))
        inventory_service.post_movement(self.ws, "M1")
        self.assertEqual(len(self.postings()), 1)
        for price, text in ((None, "needs a unit price"), ("0", "greater than zero"), ("abc", "exact decimal")):
            with self.assertRaises(ip.InventoryPostingError) as raised:
                inventory_service.post_movement(self.ws, "M2", unit_price=price)
            self.assertIn(text, str(raised.exception))
        with self.assertRaises(ip.InventoryPostingError) as raised:
            inventory_service.post_movement(self.ws, "M2", unit_price="5.00", settlement="bogus")
        self.assertIn("not supported", str(raised.exception))
        with self.assertRaises(ip.InventoryPostingError):
            inventory_service.post_movement(self.ws, "NOPE", unit_price="5.00")
        self.assertEqual(len(self.postings()), 1)

        # Incomplete stock is refused before any posting.
        self.save([movement("M1", 5, "purchase", "5", "10.00"), movement("M2", 6, "sale", "99")])
        with self.assertRaises(ip.InventoryPostingError) as raised:
            inventory_service.post_movement(self.ws, "M2", unit_price="5.00")
        self.assertIn("on hand", str(raised.exception))
        self.assertEqual(len(self.postings()), 1)

        # Missing roles are named; a wrong account type is refused when the mapping is saved.
        self.save([movement("M1", 5, "purchase", "5", "10.00"), movement("M2", 6, "sale", "2")])
        inventory_service.save_accounts(self.ws, {"inventory": self.inventory_account,
                                                   "payable": self.accounts["payable"]})
        with self.assertRaises(ip.InventoryPostingError) as raised:
            inventory_service.post_movement(self.ws, "M2", unit_price="5.00")
        self.assertIn("Cost of goods sold", str(raised.exception))
        self.assertIn("Sales income", str(raised.exception))
        self.assertEqual(len(self.postings()), 1)
        with self.assertRaises(ip.InventoryPostingError) as raised:
            inventory_service.save_accounts(self.ws, {"inventory": self.accounts["sales"]})
        self.assertIn("needs an account of type ASSET", str(raised.exception))
        self.assertEqual(ip.saved_accounts(CompanyStore(self.path)),
                         {"inventory": self.inventory_account, "payable": self.accounts["payable"]})
        with self.assertRaises(ip.InventoryPostingError) as raised:
            ip.post_movement(None, self.path, "M2", unit_price="5.00")
        self.assertIn("GnuCash engine", str(raised.exception))
        self.assertEqual(len(self.postings()), 1)

    def test_account_picker_choices_and_suggestions(self):
        catalog = inventory_posting.available_accounts(self.service, self.path)
        names = {account["name"] for account in catalog}
        self.assertIn("Inventory", names)
        self.assertIn("Sales", names)
        self.assertNotIn("Assets", names)  # placeholder groups are not offered
        self.assertNotIn("Expenses", names)
        suggested = inventory_posting.suggest_accounts(self.service, self.path, {})
        self.assertEqual(suggested["inventory"], self.inventory_account)
        self.assertEqual(suggested["sales"], self.chart["Sales"])
        self.assertEqual(suggested["payable"], self.chart["Accounts payable"])
        self.assertEqual(suggested["receivable"], self.chart["Accounts receivable"])
        self.assertEqual(suggested["bank"], self.chart["Operating bank"])
        self.assertEqual(suggested["cogs"], "")  # two expense accounts, neither named as COGS
        self.assertEqual(suggested["adjustment"], "")
        self.assertEqual(inventory_posting.suggest_accounts(self.service, self.path), self.accounts)
        saved = inventory_posting.suggest_accounts(self.service, self.path, {"cogs": self.accounts["cogs"]})
        self.assertEqual(saved["cogs"], self.accounts["cogs"])
        with self.assertRaises(ip.InventoryPostingError):
            inventory_posting.validate_accounts(self.service, self.path, {"unknown": self.chart["Sales"]})
        self.assertEqual(inventory_posting.validate_accounts(self.service, self.path, {"sales": self.chart["Sales"]}),
                         {"sales": self.chart["Sales"]})
        self.assertEqual(inventory_posting.available_accounts(None, self.path), [])


if __name__ == "__main__":
    unittest.main()
