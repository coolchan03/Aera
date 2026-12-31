"""A check written with a bank account posts the payment; voiding it reverses the entry."""
import unittest
from decimal import Decimal as D

import test_sales_and_statements as base
from aera.ui import check_service, entry_service


class Tests(unittest.TestCase):
    setUp = base.Tests.setUp

    def balance(self, account):
        return sum((D(v) for p in entry_service.saved_postings(self.ws) for a, v in p["splits"] if a == account),
                   D("0"))

    def write(self, account_name):
        book, _pdf = check_service.write(self.ws, payee="Paper Co", amount="25.00", day="2026-05-01", memo="Paper",
                                         account=account_name, first_number="100")
        return book

    def test_post_then_void(self):
        bank_id, bank = next((i, n) for i, n, t in self.accounts if t == "BANK")
        cost_id, cost = next((i, n) for i, n, t in self.accounts if t == "EXPENSE")
        check_service.record(self.ws, self.write(cost), bank)
        self.assertEqual((self.balance(cost_id), self.balance(bank_id)), (D("25.00"), D("-25.00")))
        check_service.record(self.ws, self.write("anything"), "")  # recorded only
        check_service.void(self.ws, 101, "spoiled")
        self.assertEqual(self.balance(cost_id), D("25.00"))
        check_service.void(self.ws, 100, "lost")
        self.assertEqual((self.balance(cost_id), self.balance(bank_id)), (D("0"), D("0")))
        self.assertEqual([r[4] for r in check_service.rows(self.ws)], ["void", "void"])

    def test_a_bad_account_records_nothing(self):
        bank = next(n for _i, n, t in self.accounts if t == "BANK")
        with self.assertRaises(ValueError):
            check_service.record(self.ws, self.write("No such account"), bank)
        self.assertEqual(check_service.rows(self.ws), [])
        self.assertEqual(entry_service.saved_postings(self.ws), [])


if __name__ == "__main__":
    unittest.main()
