"""Command producers that hand journals to the shared company boundary."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from aera.ar_ap import ArApBook
from aera.bank_feeds import BankFeedBook
from aera.company import CompanyService
from aera.engine import NativeResult
from aera.models import AccountView, BookView, ValidatedPosting
from aera.payment_links import PaymentLinkBook, VerifiedPaymentEvent
from aera.planning import OverheadAllocationBook


class _Stripe:
    provider = "stripe"

    def create_checkout(self, *, token, link_id, document_id, amount, currency, expires_at):
        return f"https://checkout.example/session/{link_id}"

    def verify_webhook(self, payload, signature):
        if signature != "valid-signature":
            raise ValueError("invalid signature")
        return VerifiedPaymentEvent(**payload)


class _JournalEngine:
    def __init__(self):
        self.commands = []

    @staticmethod
    def view(metadata):
        company_id = metadata["company_id"]
        return BookView(company_id, "USD", 100, tuple(
            AccountView(account_id, company_id, "USD", 100, account_type)
            for account_id, account_type in (
                ("a" * 32, "ASSET"), ("b" * 32, "EXPENSE"),
                ("c" * 32, "ASSET"), ("d" * 32, "ASSET"), ("e" * 32, "EXPENSE"))))

    def create(self, profile, _template):
        metadata = {**profile.__dict__, "native_engine": {"name": "test"}}
        return NativeResult(b"TEST-ONLY-BOOK-0", self.view(metadata))

    def inspect(self, payload, metadata):
        return NativeResult(payload, self.view(metadata))

    def post(self, payload, metadata, posting):
        if not isinstance(posting, ValidatedPosting):
            raise AssertionError("Producer bypassed the validated journal boundary.")
        self.commands.append(posting)
        return NativeResult(payload + b"-posted-" + str(len(self.commands)).encode(),
                            self.view(metadata), uuid4().hex)


class PostingProducerRouteTests(unittest.TestCase):
    def test_reviewed_bank_feed_and_verified_payment_use_company_post(self):
        with tempfile.TemporaryDirectory() as directory:
            engine = _JournalEngine()
            service = CompanyService(engine)
            path = Path(directory) / "company.aera"
            store = service.create(path, name="Producer route fixture")
            company_id = store.read().metadata["company_id"]

            feed = BankFeedBook()
            feed.grant_consent(provider="simplefin", account_id="bank-1", consent_id="consent-1")
            feed.sync(provider="simplefin", account_id="bank-1", consent_id="consent-1",
                      sync_id="sync-1", transactions=({"id": "tx-1", "amount": "-42.50",
                      "date": "2026-12-07", "payee": "Office Supply Co"},))
            row = feed.review_queue(provider="simplefin", account_id="bank-1", sync_id="sync-1")[0]
            feed.review_transaction(provider="simplefin", account_id="bank-1", sync_id="sync-1",
                                    transaction_id="tx-1", vendor_id="vendor-1",
                                    category_id="supplies", ledger_account_id="b" * 32,
                                    reviewer_id="reviewer", review_id="review-1")
            bank_command = feed.posting_command(
                provider="simplefin", account_id="bank-1", sync_id="sync-1", transaction_id="tx-1",
                company_id=company_id, currency="USD", bank_ledger_account_id="a" * 32)
            bank_receipt = service.post(path, bank_command, expected_generation=0,
                                        actor="reviewer", approved=True)
            self.assertEqual(tuple(split.value_minor for split in engine.commands[0].splits),
                             (-4250, 4250))
            feed.mark_posted(provider="simplefin", account_id="bank-1", sync_id="sync-1",
                             transaction_id="tx-1", source_hash=row["source_hash"],
                             review_id="review-1", receipt=bank_receipt, company_id=company_id,
                             currency="USD", bank_ledger_account_id="a" * 32)

            ar = ArApBook()
            ar.add_document("invoice", "INV-1", "customer-1", "100.00")
            links = PaymentLinkBook(ar, {"stripe": _Stripe()})
            now = datetime(2026, 12, 9, tzinfo=timezone.utc)
            link = links.create_link("link-1", "INV-1", "stripe", now + timedelta(days=1), now=now)
            links.record_webhook("stripe", {"event_id": "evt-1", "token": link["token"],
                "document_id": "INV-1", "amount": "30.00", "currency": "USD", "fee": "1.00",
                "status": "succeeded", "provider_reference": "ch-1"}, "valid-signature", now=now)
            payment_command = links.posting_command(
                "stripe", "evt-1", company_id=company_id, currency="USD", posted_on=now.date(),
                clearing_account_id="c" * 32, receivable_account_id="d" * 32,
                fee_account_id="e" * 32)
            payment_receipt = service.post(path, payment_command, expected_generation=1,
                                           actor="reviewer", approved=True)
            self.assertEqual(tuple(split.value_minor for split in engine.commands[1].splits),
                             (2900, 100, -3000))
            links.mark_posted("stripe", "evt-1", command=payment_command,
                              native_receipt=payment_receipt, company_id=company_id)

            overhead = OverheadAllocationBook()
            overhead.define_pool("rent", "Shop rent", "10.00", "rent-invoice")
            overhead.define_driver("rent", "units", {"job-a": "1", "job-b": "1"},
                                   "units-review")
            overhead.allocate("rent", period_start=now.date(), period_end=now.date(),
                              run_id="rent-run", targets={"job-a": "hour", "job-b": "hour"})
            allocation_command = overhead.posting_command(
                "rent-run", company_id=company_id, currency="USD", pool_account_id="b" * 32,
                target_account_ids={"job-a": "c" * 32, "job-b": "d" * 32})
            allocation_receipt = service.post(path, allocation_command, expected_generation=2,
                                              actor="reviewer", approved=True)
            self.assertEqual(tuple(split.value_minor for split in engine.commands[2].splits),
                             (-1000, 500, 500))

            snapshot, _ = service.inspect(path)
            self.assertEqual(snapshot.generation, 3)
            self.assertEqual(allocation_receipt.generation, 3)
            self.assertEqual(len(engine.commands), 3)
            self.assertEqual(ar.document_snapshot("INV-1").balance, "70.00")


if __name__ == "__main__":
    unittest.main()
