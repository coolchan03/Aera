"""Voiding the entry behind a bank line puts the line back under review."""
import unittest
from decimal import Decimal

from aera import bank_review
from aera.storage import CompanyStore
from aera.ui import entry_service, services
import test_sales_and_statements as base


class Tests(unittest.TestCase):
    setUp = base.Tests.setUp

    def test_void_releases_the_line(self):
        bank = next(i for i, _n, t in self.accounts if t == "BANK")
        other = next(i for i, _n, t in self.accounts if t == "EXPENSE")
        services.import_bank_file(self.ws, b"Date,Description,Amount\n2026-03-01,Ink,-9.00\n", "s.csv",
                                  bank_account_id=bank, granted_by="A",
                                  mapping={"name": "m", "fields": {"date": "Date", "payee": "Description", "amount": "Amount"}})
        def line():
            return bank_review.read_book(CompanyStore(self.ws.path)).lines[0]
        services.bank_categorise(self.ws, line().provider_id, other)
        services.bank_post(self.ws, line().provider_id, actor="A")
        services.void_posting(self.ws, line().command_id, "2026-03-02", "Wrong account")
        self.assertEqual((line().status, line().command_id), ("unmatched", None))
        services.bank_categorise(self.ws, line().provider_id, other)
        services.bank_post(self.ws, line().provider_id, actor="A")
        self.assertEqual(line().status, "posted")
        spent = sum(float(v) for p in entry_service.saved_postings(self.ws) for a, v in p["splits"] if a == bank)
        self.assertEqual(spent, -9.0)  # the corrected entry really is in the books, once

    def test_unmatch_keeps_the_entry_and_refuses_posted_lines(self):
        bank = next(i for i, _n, t in self.accounts if t == "BANK")
        other = next(i for i, _n, t in self.accounts if t == "EXPENSE")
        services.import_bank_file(self.ws, b"Date,Description,Amount\n2026-03-01,Ink,-9.00\n", "s.csv",
                                  bank_account_id=bank, granted_by="A",
                                  mapping={"name": "m", "fields": {"date": "Date", "payee": "Description",
                                                                   "amount": "Amount"}})
        entry = entry_service.new_register_command(self.ws, bank, other, "2026-03-01", "Ink by hand",
                                                   None, Decimal("9.00"))
        entry_service.post_command(self.ws, entry)
        store = CompanyStore(self.ws.path)
        provider = bank_review.read_book(store).lines[0].provider_id
        services.bank_match(self.ws, provider, entry.command_id)
        bank_review.unmatch(store, provider)
        self.assertEqual(bank_review.read_book(store).lines[0].status, "unmatched")
        self.assertEqual(len(entry_service.saved_postings(self.ws)), 1)
        services.bank_categorise(self.ws, provider, other)
        services.bank_post(self.ws, provider, actor="A")
        with self.assertRaisesRegex(bank_review.BankReviewError, "Void the entry"):
            bank_review.unmatch(store, provider)


if __name__ == "__main__":
    unittest.main()
