"""Profit from earlier fiscal years is shown apart from this year's."""
import unittest
from decimal import Decimal as D

import test_sales_and_statements as base
from aera.ui import entry_service, services


class Tests(unittest.TestCase):
    setUp = base.Tests.setUp

    def equity(self, end, columns="total"):
        report = services.run_report(self.ws, "balance_sheet", "2026-01-01", end, columns=columns)
        return {row[0]: list(row[2:]) for row in report.rows[1:] if not row[1]}

    def test_split_at_the_fiscal_year(self):
        bank = next(i for i, _n, t in self.accounts if t == "BANK")
        income = next(i for i, _n, t in self.accounts if t == "INCOME")
        for day, amount in (("2026-06-01", "100.00"), ("2027-01-01", "30.00")):
            entry_service.post_command(self.ws, entry_service.new_register_command(
                self.ws, bank, income, day, "Sale", D(amount), None))
        first, second = self.equity("2026-12-31"), self.equity("2027-01-31")
        self.assertEqual(first["Current earnings"], ["100.00"])
        self.assertNotIn("Earnings from earlier years", first)
        self.assertEqual((second["Earnings from earlier years"], second["Current earnings"]), (["100.00"], ["30.00"]))
        self.assertEqual(second["Total equity"], ["130.00"])
        years = self.equity("2027-12-31", columns="year")
        self.assertEqual(years["Earnings from earlier years"], ["0.00", "100.00"])
        self.assertEqual(years["Current earnings"], ["100.00", "30.00"])
        versus = services.run_report(self.ws, "balance_sheet_vs_last_year", "2027-01-01", "2027-01-31")
        row = next(r for r in versus.rows if r[0] == "Earnings from earlier years")
        self.assertEqual(list(row[2:5]), ["100.00", "0.00", "100.00"])


if __name__ == "__main__":
    unittest.main()
