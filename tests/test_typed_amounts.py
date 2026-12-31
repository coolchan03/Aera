"""Amounts typed with thousands separators are accepted; a misplaced comma is refused."""
import unittest
from decimal import Decimal as D

import test_sales_and_statements as base
from aera import amounts
from aera.ui import entries, sales, services


class Tests(unittest.TestCase):
    setUp = base.Tests.setUp

    def test_plain(self):
        for typed, meant in (("1,200", "1200"), ("$1,200.50", "1200.50"), ("-$2,000", "-2000"), ("5", "5"),
                             ("1,5", "1,5"), ("12,00", "12,00"), ("", "")):
            self.assertEqual(amounts.plain(typed), meant, typed)
        self.assertEqual(entries.parse_amount("1,200.50"), D("1200.50"))
        with self.assertRaises(entries.EntryError):
            entries.parse_amount("1,5")

    def test_sale_and_payment_with_commas(self):
        services.save_party(self.ws, {"kind": "customer", "name": "Big"})
        bank = next(n for _i, n, t in self.accounts if t == "BANK")
        income = next(n for _i, n, t in self.accounts if t == "INCOME")
        number, total = sales.record_receipt(self.ws, ["Big", "2026-03-02", bank, "", ""],
                                             [["Machine", income, "1", "12,500.00", ""]])
        self.assertEqual(total, D("12500.00"))
        report = services.run_report(self.ws, "sales_by_item", "2026-01-01", "2026-12-31")
        self.assertIn("12500.00", [r[-1] for r in report.rows])
        party = services.list_parties(self.ws)[0]["id"]
        invoice = services.create_document(self.ws, "AR", party, "1,000.00", "2026-03-03")
        services.post_document(self.ws, invoice)
        services.record_payment_as(self.ws, invoice, "1,000.00", "2026-03-04", "PAY-1")
        services.post_payment(self.ws, invoice, "PAY-1")


if __name__ == "__main__":
    unittest.main()
