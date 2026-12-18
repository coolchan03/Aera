"""Deposit fee decision: a merchant fee is an expense and the customer's invoice is cleared by the GROSS amount.

Controlled and synthetic only. The native ledger check is in tests/test_native_arap.py.
"""
from decimal import Decimal as D
from pathlib import Path
import tempfile
import unittest

from aera import arap_posting as ap
from aera import party_book
from aera.ar_ap import ReceivablesBook
from aera.receivables import allocate_deposit
from aera.storage import CompanyStore
from aera.company_records import update_group
from tests.test_deposit_posting import COMPANY, _FakeService, synthetic_company


OPEN = [{"id": "INV-1", "party": "cust-1", "balance": D("125.20"), "date": "2026-03-01"}]


class GrossAllocationTests(unittest.TestCase):
    def test_invoice_is_cleared_by_gross_and_excess_is_held(self):
        result = allocate_deposit(D("150.00"), OPEN, party="cust-1", merchant_fee=D("3.00"))
        self.assertEqual([(a.item_id, a.amount) for a in result.allocations], [("INV-1", D("125.20"))])
        self.assertEqual(result.unapplied, D("24.80"))
        self.assertEqual(result.fee, D("3.00"))

    def test_book_clears_invoice_to_zero_and_records_fee_and_excess(self):
        book = ReceivablesBook()
        book.create("AR", "INV-1", "cust-1", D("125.20"), "2026-03-01")
        result = book.deposit("cust-1", D("150.00"), D("3.00"), "DEP-1", on="2026-04-02")
        self.assertEqual(result["fee"], D("3.00"))
        self.assertEqual(result["unapplied"], D("24.80"))
        self.assertEqual(book.balance("INV-1"), D("0.00"))
        self.assertEqual(book.status("INV-1"), "paid")
        row = book.to_dict()["fees"][0]
        self.assertEqual((row["gross"], row["fee"], row["unapplied"]), ("150.00", "3.00", "24.80"))
        self.assertEqual(row["basis"], "gross")


class LegacyNetDepositTests(unittest.TestCase):
    """A deposit saved before this rule cleared the invoice by the net amount. It must not be rewritten."""

    LEGACY = {
        "documents": [{"id": "INV-1", "kind": "AR", "party": "cust-1", "posted_on": "2026-03-01",
                       "total": "125.20", "payments": [["DEP-OLD", "122.20", "2026-04-02"]],
                       "credits": [], "refunds": []}],
        "fees": [{"deposit_id": "DEP-OLD", "party": "cust-1", "fee": "3.00", "on": "2026-04-02",
                  "gross": "150.00", "unapplied": "24.80"}],
    }

    def test_legacy_deposit_is_detected_and_round_trip_is_unchanged(self):
        book = ReceivablesBook.from_dict(self.LEGACY)
        self.assertEqual(book.legacy_net_deposits(), ["DEP-OLD"])
        self.assertEqual(book.to_dict(), self.LEGACY)  # loading and saving writes nothing new
        self.assertEqual(book.balance("INV-1"), D("3.00"))  # saved history kept as it was

    def test_new_deposits_and_zero_fee_deposits_are_not_flagged(self):
        book = ReceivablesBook()
        book.create("AR", "INV-1", "cust-1", D("125.20"), "2026-03-01")
        book.deposit("cust-1", D("150.00"), D("3.00"), "DEP-NEW", on="2026-04-02")
        book.create("AR", "INV-2", "cust-1", D("10.00"), "2026-03-02")
        book.deposit("cust-1", D("10.00"), D("0"), "DEP-ZERO", on="2026-04-03")
        self.assertEqual(book.legacy_net_deposits(), [])

    def test_legacy_deposit_is_refused_for_posting_with_a_review_reason(self):
        with tempfile.TemporaryDirectory(prefix="deposit-legacy-") as folder:
            path, store, customer = synthetic_company(folder)
            book = ReceivablesBook.from_dict(self.LEGACY)
            update_group(store, "receivables", ReceivablesBook, lambda b: (book, None))
            service = _FakeService({})
            with self.assertRaises(ap.DepositNeedsReview) as raised:
                ap.post_deposit(service, path, "DEP-OLD", actor="synthetic-test")
            self.assertIn("net", str(raised.exception))
            self.assertIn("review", str(raised.exception).lower())
            self.assertEqual(service.posts, [])  # no native call

    def test_history_shows_needs_review_with_reason(self):
        with tempfile.TemporaryDirectory(prefix="deposit-legacy-") as folder:
            path, store, customer = synthetic_company(folder)
            legacy = {
                "documents": [dict(self.LEGACY["documents"][0], party=customer)],
                "fees": [dict(self.LEGACY["fees"][0], party=customer)]}
            book = ReceivablesBook.from_dict(legacy)
            update_group(store, "receivables", ReceivablesBook, lambda b: (book, None))
            row = party_book.party_history(store, customer)["deposits"][0]
            self.assertTrue(row["ledger"].startswith("needs review: "), row["ledger"])
            self.assertIn("net", row["reason"])
            self.assertEqual(book.to_dict(), legacy)  # the saved state was not rewritten


class BuilderGrossCheckTests(unittest.TestCase):
    def test_gross_must_equal_applied_plus_unapplied(self):
        accounts = {"receivable": "r", "bank": "b", "expense": "e"}
        ok = {"deposit_id": "DEP-1", "on": "2026-04-02", "gross": "150.00", "fee": "3.00",
              "applied": "125.20", "unapplied": "24.80"}
        command = ap.deposit_command(ok, accounts, COMPANY)
        self.assertEqual(sum(D(s.value) for s in command.splits), D("0"))
        with self.assertRaises(ap.ArapPostingError):
            ap.deposit_command(dict(ok, applied="122.20", unapplied="24.80"), accounts, COMPANY)


if __name__ == "__main__":
    unittest.main()
