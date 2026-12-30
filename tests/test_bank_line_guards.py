"""A bank line cannot be filed under its own bank account, and refusals name the line, not its id."""
import unittest

import test_sales_and_statements as base
from aera import bank_review
from aera.storage import CompanyStore
from aera.ui import services


class Tests(unittest.TestCase):
    setUp = base.Tests.setUp

    def test_own_account_refused_and_readable_message(self):
        bank = next(i for i, _n, t in self.accounts if t == "BANK")
        other = next(i for i, _n, t in self.accounts if t == "EXPENSE")
        services.import_bank_file(
            self.ws, b"Date,Description,Amount\n2026-03-04,Coffee,-4.50\n", "s.csv", bank_account_id=bank,
            granted_by="A", mapping={"name": "m", "fields": {"date": "Date", "payee": "Description", "amount": "Amount"}})
        line = bank_review.read_book(CompanyStore(self.ws.path)).lines[0].provider_id
        with self.assertRaisesRegex(bank_review.BankReviewError, "filed under the bank account"):
            services.bank_categorise(self.ws, line, bank)
        services.bank_categorise(self.ws, line, other)
        services.bank_post(self.ws, line, actor="A")
        with self.assertRaisesRegex(bank_review.BankReviewError, "already posted"):
            services.bank_post(self.ws, line, actor="A")
        with self.assertRaises(bank_review.BankReviewError) as refused:
            services.bank_categorise(self.ws, line, other)
        self.assertIn("'Coffee'", str(refused.exception))
        self.assertNotIn(line, str(refused.exception))



class SyncMessageTests(unittest.TestCase):
    setUp = base.Tests.setUp

    def test_a_failed_connection_says_nothing_was_saved_once(self):
        bank = next(i for i, _n, t in self.accounts if t == "BANK")
        with self.assertRaises(bank_review.BankReviewError) as failed:
            services.bank_sync_simplefin(self.ws, "https://u:p@127.0.0.1:9/x", bank, "2026-01-01", granted_by="A")
        self.assertEqual(str(failed.exception).count("Nothing was saved"), 1)
        self.assertNotIn("..", str(failed.exception))

if __name__ == "__main__":
    unittest.main()
