"""Undoing the newest bank reconciliation, on the built-in engine."""
import unittest

import test_sales_and_statements as base
from aera import bank_review
from aera.company_records import load_state
from aera.postings import read_postings
from aera.storage import CompanyStore
from aera.ui import services


class Tests(unittest.TestCase):
    setUp = base.Tests.setUp

    def test_undo_then_reconcile_again(self):
        bank = next(i for i, _n, t in self.accounts if t == "BANK")
        other = next(i for i, _n, t in self.accounts if t == "EXPENSE")
        services.import_bank_file(self.ws, b"Date,Description,Amount\n2026-03-02,Ink,-9.00\n", "s.csv",
                                  bank_account_id=bank, granted_by="A",
                                  mapping={"name": "m", "fields": {"date": "Date", "payee": "Description",
                                                                   "amount": "Amount"}})
        store = CompanyStore(self.ws.path)
        line = bank_review.read_book(store).lines[0].provider_id
        services.bank_categorise(self.ws, line, other)
        services.bank_post(self.ws, line, actor="A")

        def flag():
            entry = read_postings(store)[-1]
            _snapshot, native = self.ws.service.inspect(self.ws.path)
            transaction = next(t for t in native.details["transactions"]
                               if t["id"] == entry["native_transaction_id"])
            return next(s["reconcile"] for s in transaction["splits"] if s["account_id"] == bank)

        def reconcile():
            preview = bank_review.reconciliation_preview(store, statement_date="2026-03-31", beginning="0.00",
                                                         ending="-9.00", audit_entries=[])
            bank_review.reconcile_native(store, self.ws.service, statement_date="2026-03-31", beginning="0.00",
                                         ending="-9.00", actor="A", audit_entries=[], confirmed=preview)

        with self.assertRaisesRegex(bank_review.BankReviewError, "no reconciliation"):
            services.bank_undo_reconciliation(self.ws, actor="A")
        for _round in range(3):  # redone twice: each time the marks are really written again
            reconcile()
            self.assertEqual(flag(), "y")
            self.assertEqual(services.bank_undo_reconciliation(self.ws, actor="A"), "2026-03-31")
            self.assertEqual(flag(), "n")
            self.assertEqual(load_state(store)["reconciliation"].records(bank), ())


if __name__ == "__main__":
    unittest.main()
