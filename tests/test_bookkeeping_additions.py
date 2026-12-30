"""Sales tax payments, deposits, printed orders, inventory valuation and income budgets."""
import unittest
from decimal import Decimal as D

from aera.company_records import update_group
from aera.ui import entry_service, services
from aera.ui.worksheet_logic import DepositsSheet, PaySalesTaxSheet
from tests import test_itemized_inventory as base


class Tests(base.ItemizedInventoryBase):
    def money_in(self, account, other, amount, text="Money"):
        entry_service.post_command(self.ws, entry_service.new_register_command(
            self.ws, account, other, "2026-02-01", text, D(amount), None))

    def balance(self, account):
        return sum((D(v) for p in self.postings() for a, v in p["splits"] if a == account), D(0))

    def account(self, kind):
        return next((i, n) for i, n, k in entry_service.accounts(self.ws) if k == kind)

    def test_sales_tax_payment_clears_the_liability_and_cannot_overpay(self):
        tax_id, tax = self.account("LIABILITY")
        self.money_in(self.ids["Operating bank"], tax_id, "8.25")
        sheet = PaySalesTaxSheet(self.ws)
        data = sheet.from_books({}, tax)
        self.assertEqual(data["payment"][0][3], "8.25")
        data["payment"][0][2] = "Operating bank"
        with self.assertRaisesRegex(ValueError, "no more than"):
            sheet.pay({"payment": [data["payment"][0][:3] + ["9.00"]]})
        sheet.pay(data)
        self.assertEqual(self.balance(tax_id), D(0))

    def test_deposit_moves_held_money_once_and_can_be_redone_after_a_void(self):
        held = self.ids["Equipment"]  # any asset account can hold money
        self.money_in(held, self.sales, "40.00", "Cash sale")
        self.money_in(held, self.sales, "2.50", "Another")
        sheet = DepositsSheet(self.ws)
        data = sheet.from_books({}, "Equipment")
        data["deposit"][0][2] = "Operating bank"
        sheet.make(data)
        self.assertEqual(self.balance(held), D(0))
        deposit_entry = self.postings()[-1]["splits"]
        self.assertEqual({a: D(v) for a, v in deposit_entry},
                         {self.ids["Operating bank"]: D("42.50"), held: D("-42.50")})
        with self.assertRaisesRegex(ValueError, "Nothing is waiting"):
            sheet.from_books({}, "Equipment")
        with self.assertRaisesRegex(ValueError, "already deposited"):
            sheet.make(data)
        deposit = self.postings()[-1]["command_id"]
        services.void_posting(self.ws, deposit, "2026-02-02", "Wrong bank")
        self.assertEqual(self.balance(held), D("42.50"))
        self.assertEqual(len(sheet.from_books({}, "Equipment")["items"]), 2)

    def test_printed_estimate_and_inventory_valuation(self):
        row = ["E-1", "estimate", "Synthetic Customer", "100.00", "draft", "", "", "8.25", "x"]
        data = {"orders": [row], "lines": [["E-1", "", "Work", "Sales", "4", "25.00", "", ""]]}
        update_group(self.store, "orders", dict, lambda _c: (data, None))
        choice = services.ORDER_CHOICE + "E-1"
        self.assertIn(choice, [c for c, _label in services.report_accounts(self.ws)])
        report = services.run_report(self.ws, "printed_order", "2026-01-01", "2026-12-31", choice)
        self.assertEqual(report.rows[-1][-1].replace(",", ""), "108.25")
        value = services.run_report(self.ws, "inventory_valuation", "2026-01-01", "2026-12-31")
        self.assertEqual(value.rows[1][0], "WIDGET")
        self.assertEqual(value.rows[-1][-1], "120.00")

    def test_income_budget_typed_as_positive(self):
        self.money_in(self.ids["Operating bank"], self.sales, "150.00")
        for typed in ("100", "-100"):
            services.save_budget_rows(self.ws, "I" + typed, [("Sales", "2026-02", typed)])
            (row,) = services.budget_variance(self.ws, "I" + typed)[1]
            self.assertEqual((row.budget, row.actual, row.variance), (D("100"), D("150.00"), D("50.00")))


if __name__ == "__main__":
    unittest.main()
