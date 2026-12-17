"""Second-person review of a sales-tax filing package before submission (M17.05)."""
from datetime import date
import json
import tempfile
import unittest
from pathlib import Path

from aera.sales_tax import SalesTaxBook, SQLiteSalesTaxActivityStore, TaxRuleError


def taxed_book(book):
    book.add_rule("TX", "rate", "8.25", date(2026, 1, 1), "rule-source")
    # $100.00 x 8.25% = $8.25 and $40.00 x 8.25% = $3.30: $11.55 due for December.
    book.record_activity("sale-1", "2026-12", book.calculate("TX", "100.00", date(2026, 12, 2)), "invoice-1")
    book.record_activity("sale-2", "2026-12", book.calculate("TX", "40.00", date(2026, 12, 9)), "invoice-2")
    return book


class FilingReviewTests(unittest.TestCase):
    def test_only_a_second_person_can_approve_and_only_then_submit(self):
        book = taxed_book(SalesTaxBook())
        package = book.filing_package("TX", "2026-12")
        self.assertEqual(json.loads(package["content"])["summary"]["total_tax_due"], "11.55")
        self.assertEqual(book.filing_review_status(package)["status"], "not_prepared")
        with self.assertRaisesRegex(TaxRuleError, "must be prepared before"):
            book.review_filing_package(package, review_id="r0", reviewer="rita",
                                       decision="approved", occurred_on=date(2027, 1, 4))
        book.prepare_filing_for_review(package, review_id="p1", preparer="pat",
                                       occurred_on=date(2027, 1, 3))
        self.assertEqual(book.filing_review_status(package)["status"], "awaiting_review")
        with self.assertRaisesRegex(TaxRuleError, "cannot also review"):
            book.review_filing_package(package, review_id="r1", reviewer="pat",
                                       decision="approved", occurred_on=date(2027, 1, 4))
        with self.assertRaisesRegex(TaxRuleError, "cannot also review"):
            book.review_filing_package(package, review_id="r1", reviewer=" PAT ",
                                       decision="approved", occurred_on=date(2027, 1, 4))
        with self.assertRaisesRegex(TaxRuleError, "dated before"):
            book.review_filing_package(package, review_id="r1", reviewer="rita",
                                       decision="approved", occurred_on=date(2027, 1, 2))
        with self.assertRaisesRegex(TaxRuleError, "reviewer must approve"):
            book.record_filing_receipt(package, action="submitted", receipt_id="s1", actor="pat",
                                       occurred_on=date(2027, 1, 5), approved=True)
        approved = book.review_filing_package(package, review_id="r1", reviewer="rita",
                                              decision="approved", occurred_on=date(2027, 1, 4))
        self.assertIs(book.review_filing_package(package, review_id="r1", reviewer="rita",
                                                 decision="approved", occurred_on=date(2027, 1, 4)),
                      approved)
        with self.assertRaisesRegex(TaxRuleError, "changed details"):
            book.review_filing_package(package, review_id="r1", reviewer="rita",
                                       decision="approved", occurred_on=date(2027, 1, 5))
        with self.assertRaisesRegex(TaxRuleError, "must be prepared before"):
            book.review_filing_package(package, review_id="r2", reviewer="sam",
                                       decision="rejected", occurred_on=date(2027, 1, 5), note="late")
        with self.assertRaisesRegex(TaxRuleError, "before the date it was approved"):
            book.record_filing_receipt(package, action="submitted", receipt_id="s1", actor="pat",
                                       occurred_on=date(2027, 1, 3), approved=True)
        submitted = book.record_filing_receipt(package, action="submitted", receipt_id="s1",
                                               actor="pat", occurred_on=date(2027, 1, 5), approved=True)
        # Replaying the same receipt returns it without a second review check.
        self.assertEqual(dict(book.record_filing_receipt(package, action="submitted", receipt_id="s1",
                                                         actor="pat", occurred_on=date(2027, 1, 5),
                                                         approved=True)), dict(submitted))
        paid = book.record_filing_receipt(package, action="payment", receipt_id="pay1", actor="pat",
                                          occurred_on=date(2027, 1, 6), approved=True, amount="11.55")
        self.assertEqual((submitted["status"], paid["status"]), ("submitted", "paid"))

    def test_a_change_after_approval_needs_a_new_review_and_rejection_needs_a_reason(self):
        book = taxed_book(SalesTaxBook())
        package = book.filing_package("TX", "2026-12")
        book.prepare_filing_for_review(package, review_id="p1", preparer="pat", occurred_on=date(2027, 1, 3))
        book.review_filing_package(package, review_id="r1", reviewer="rita",
                                   decision="approved", occurred_on=date(2027, 1, 4))
        # A late $10.00 sale adds $0.83 (10 x 8.25% = 0.825, rounded half up), making $12.38.
        book.record_activity("sale-3", "2026-12", book.calculate("TX", "10.00", date(2026, 12, 30)), "invoice-3")
        with self.assertRaisesRegex(TaxRuleError, "stale"):
            book.filing_review_status(package)
        changed = book.filing_package("TX", "2026-12")
        self.assertEqual(json.loads(changed["content"])["summary"]["total_tax_due"], "12.38")
        self.assertEqual(book.filing_review_status(changed)["status"], "not_prepared")
        book.prepare_filing_for_review(changed, review_id="p2", preparer="pat", occurred_on=date(2027, 1, 6))
        with self.assertRaisesRegex(TaxRuleError, "needs a note"):
            book.review_filing_package(changed, review_id="r2", reviewer="rita",
                                       decision="rejected", occurred_on=date(2027, 1, 7))
        book.review_filing_package(changed, review_id="r2", reviewer="rita", decision="rejected",
                                   occurred_on=date(2027, 1, 7), note="Invoice 3 belongs in January.")
        self.assertEqual(book.filing_review_status(changed)["status"], "rejected")
        with self.assertRaisesRegex(TaxRuleError, "reviewer must approve"):
            book.record_filing_receipt(changed, action="submitted", receipt_id="s2", actor="pat",
                                       occurred_on=date(2027, 1, 8), approved=True)
        # A rejected package can go back for review after a recheck and then be approved.
        book.prepare_filing_for_review(changed, review_id="p3", preparer="pat", occurred_on=date(2027, 1, 8),
                                       note="Invoice 3 shipped December 30, so it stays in December.")
        self.assertEqual(book.filing_review_status(changed)["status"], "awaiting_review")
        with self.assertRaisesRegex(TaxRuleError, "already sent"):
            book.prepare_filing_for_review(changed, review_id="p4", preparer="pat", occurred_on=date(2027, 1, 8))
        book.review_filing_package(changed, review_id="r3", reviewer="rita", decision="approved",
                                   occurred_on=date(2027, 1, 9))
        self.assertEqual([event["action"] for event in book.filing_review_status(changed)["history"]],
                         ["prepared", "rejected", "prepared", "approved"])
        self.assertEqual(book.record_filing_receipt(changed, action="submitted", receipt_id="s2", actor="pat",
                                                    occurred_on=date(2027, 1, 9), approved=True)["status"],
                         "submitted")

    def test_reviews_survive_reopen_and_failed_writes_leave_no_trace(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "tax.sqlite"
            book = taxed_book(SalesTaxBook.open(SQLiteSalesTaxActivityStore(path), "co-1", create=True))
            package = book.filing_package("TX", "2026-12")
            book.prepare_filing_for_review(package, review_id="p1", preparer="pat",
                                           occurred_on=date(2027, 1, 3))
            with self.assertRaises(TaxRuleError):
                book.review_filing_package(package, review_id="r1", reviewer="pat",
                                           decision="approved", occurred_on=date(2027, 1, 4))
            book.review_filing_package(package, review_id="r1", reviewer="rita",
                                       decision="approved", occurred_on=date(2027, 1, 4), note="Tied to invoices.")
            reopened = SalesTaxBook.open(SQLiteSalesTaxActivityStore(path), "co-1")
            status = reopened.filing_review_status(reopened.filing_package("TX", "2026-12"))
            self.assertEqual(status["status"], "approved")
            self.assertEqual([(event["action"], event["actor"]) for event in status["history"]],
                             [("prepared", "pat"), ("approved", "rita")])
            reopened.record_filing_receipt(reopened.filing_package("TX", "2026-12"), action="submitted",
                                           receipt_id="s1", actor="pat", occurred_on=date(2027, 1, 5),
                                           approved=True)

    def test_older_snapshots_without_reviews_still_open(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "tax.sqlite"
            store = SQLiteSalesTaxActivityStore(path)
            book = taxed_book(SalesTaxBook.open(store, "co-1", create=True))
            revision, payload = store.load("co-1")
            payload.pop("filing_reviews")
            payload["schema_version"] = 2
            store.save("co-1", revision, payload)
            older = SalesTaxBook.open(SQLiteSalesTaxActivityStore(path), "co-1")
            self.assertEqual(older.filing_review_status(older.filing_package("TX", "2026-12"))["status"],
                             "not_prepared")
            self.assertEqual(len(book.activities), len(older.activities))


if __name__ == "__main__":
    unittest.main()
