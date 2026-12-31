"""Voided entries: opening balances can be entered again, and a bank line cannot be matched to one."""
import unittest
from decimal import Decimal

import test_sales_and_statements as base
from aera import bank_review
from aera.storage import CompanyStore
from aera.ui import entry_service, sales, services


class Tests(unittest.TestCase):
    setUp = base.Tests.setUp

    def names(self):
        return (next((i, n) for i, n, t in self.accounts if t == "BANK"),
                next(i for i, _n, t in self.accounts if t == "EXPENSE"),
                next(n for _i, n, t in self.accounts if t == "EQUITY"))

    def test_opening_balances_again_after_a_void(self):
        (_bank_id, bank), _cost, equity = self.names()
        rows = [[bank, "100.00"]]
        sales.opening_balances(self.ws, "2026-01-01", equity, rows)
        with self.assertRaisesRegex(ValueError, "already entered"):
            sales.opening_balances(self.ws, "2026-01-01", equity, rows)
        services.void_posting(self.ws, entry_service.saved_postings(self.ws)[0]["command_id"], "2026-01-02", "wrong")
        self.assertEqual(sales.opening_balances(self.ws, "2026-01-01", equity, [[bank, "90.00"]]), 2)  # the bank line and the equity side

    def test_a_voided_entry_cannot_be_matched(self):
        (bank, _name), cost, _equity = self.names()
        services.import_bank_file(self.ws, b"Date,Description,Amount\n2026-03-02,Ink,-9.00\n", "s.csv",
                                  bank_account_id=bank, granted_by="A",
                                  mapping={"name": "m", "fields": {"date": "Date", "payee": "Description",
                                                                   "amount": "Amount"}})
        command = entry_service.new_register_command(self.ws, bank, cost, "2026-03-02", "Ink", None, Decimal("9.00"))
        entry_service.post_command(self.ws, command)
        services.void_posting(self.ws, command.command_id, "2026-03-03", "typo")
        line = bank_review.read_book(CompanyStore(self.ws.path)).lines[0].provider_id
        with self.assertRaisesRegex(bank_review.BankReviewError, "voided"):
            services.bank_match(self.ws, line, command.command_id)


if __name__ == "__main__":
    unittest.main()
