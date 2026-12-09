import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import MappingProxyType
from uuid import uuid4

from aera.ar_ap import ArApBook
from aera.payment_links import PaymentLinkBook, PaymentLinkError, VerifiedPaymentEvent
from aera.payment_links import SQLitePaymentLinkStore
from aera.models import AccountView, BookView
from aera.storage import Receipt
from aera.validation import validate_posting


class FakeStripeAdapter:
    provider = "stripe"

    def create_checkout(self, *, token, link_id, document_id, amount, currency, expires_at):
        return f"https://checkout.example/session/{link_id}"

    def verify_webhook(self, payload, signature):
        if signature != "valid-signature":
            raise ValueError("invalid signature")
        return VerifiedPaymentEvent(**payload)


class TokenInUrlAdapter(FakeStripeAdapter):
    def create_checkout(self, *, token, link_id, document_id, amount, currency, expires_at):
        return f"https://checkout.example/session/{token}"


class PaymentLinkTests(unittest.TestCase):
    def test_persisted_checkout_rejects_a_url_that_exposes_the_aera_token(self):
        with TemporaryDirectory() as directory:
            ar = ArApBook()
            ar.add_document("invoice", "INV-1", "customer-1", "100.00")
            book = PaymentLinkBook(
                ar, {"stripe": TokenInUrlAdapter()},
                link_store=SQLitePaymentLinkStore(Path(directory) / "payment-links.sqlite"))
            now = datetime(2026, 12, 9, 12, tzinfo=timezone.utc)
            with self.assertRaises(PaymentLinkError):
                book.create_link("link-1", "INV-1", "stripe", now + timedelta(days=7), now=now)

    def test_payment_link_and_verified_settlement_survive_restart_without_storing_token(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "payment-links.sqlite"
            now = datetime(2026, 12, 9, 12, tzinfo=timezone.utc)
            ar = ArApBook()
            ar.add_document("invoice", "INV-1", "customer-1", "100.00")
            first = PaymentLinkBook(ar, {"stripe": FakeStripeAdapter()},
                                    link_store=SQLitePaymentLinkStore(path))
            link = first.create_link("link-1", "INV-1", "stripe", now + timedelta(days=7), now=now)
            event = {"event_id": "evt-1", "token": link["token"], "document_id": "INV-1",
                     "amount": "30.00", "currency": "USD", "fee": "1.00",
                     "status": "succeeded", "provider_reference": "ch-1"}
            first.record_webhook("stripe", event, "valid-signature", now=now)
            company_id = "12345678-1234-4234-8234-123456789abc"
            command = first.posting_command(
                "stripe", "evt-1", company_id=company_id, currency="USD", posted_on=now.date(),
                clearing_account_id="11111111-1111-4111-8111-111111111111",
                receivable_account_id="33333333-3333-4333-8333-333333333333",
                fee_account_id="22222222-2222-4222-8222-222222222222")
            posted = first.mark_posted(
                "stripe", "evt-1", command=command,
                native_receipt=Receipt(command.command_id, 1, "a" * 64, str(uuid4())),
                company_id=company_id)

            restarted_ar = ArApBook()
            restarted_ar.add_document("invoice", "INV-1", "customer-1", "100.00")
            restarted = PaymentLinkBook(
                restarted_ar, {"stripe": FakeStripeAdapter()},
                link_store=SQLitePaymentLinkStore(path))

            self.assertEqual(restarted_ar.document_snapshot("INV-1").balance, "70.00")
            self.assertEqual(restarted.receipts, (posted,))
            self.assertEqual(restarted.links[0]["status"], "partially_paid")
            self.assertEqual(restarted.record_webhook("stripe", event, "valid-signature", now=now), posted)
            self.assertEqual(restarted_ar.document_snapshot("INV-1").balance, "70.00")
            self.assertNotIn(link["token"].encode(), path.read_bytes())

    def test_token_scoped_invoice_link_applies_verified_partial_payments_idempotently(self):
        ar = ArApBook()
        ar.add_document("invoice", "INV-1", "customer-1", "100.00")
        book = PaymentLinkBook(ar, {"stripe": FakeStripeAdapter()})
        now = datetime(2026, 12, 9, 12, tzinfo=timezone.utc)
        link = book.create_link("link-1", "INV-1", "stripe", now + timedelta(days=7), now=now)
        self.assertTrue(link["url"].startswith("https://"))
        self.assertNotIn("token", book.links[0])
        self.assertEqual(book.links[0]["amount_limit"], "100.00")
        self.assertIsInstance(book.links[0], MappingProxyType)

        first_event = {"event_id": "evt-1", "token": link["token"], "document_id": "INV-1",
                       "amount": "30.00", "currency": "USD", "fee": "1.00",
                       "status": "succeeded", "provider_reference": "ch-1"}
        first = book.record_webhook("stripe", first_event, "valid-signature", now=now)
        self.assertEqual(first["amount"], "30.00")
        self.assertEqual(first["fee"], "1.00")
        self.assertEqual(ar.document_snapshot("INV-1").balance, "70.00")
        self.assertIs(book.record_webhook("stripe", first_event, "valid-signature", now=now), first)

        second_event = {**first_event, "event_id": "evt-2", "amount": "70.00",
                        "provider_reference": "ch-2"}
        second = book.record_webhook("stripe", second_event, "valid-signature", now=now)
        self.assertEqual(second["status"], "pending_posting")
        self.assertEqual(ar.document_snapshot("INV-1").balance, "0.00")
        self.assertEqual(book.links[0]["status"], "paid")
        self.assertEqual(len(book.receipts), 2)

    def test_verified_payment_builds_balanced_fee_journal_and_requires_matching_native_receipt(self):
        ar = ArApBook()
        ar.add_document("invoice", "INV-1", "customer-1", "100.00")
        book = PaymentLinkBook(ar, {"stripe": FakeStripeAdapter()})
        now = datetime(2026, 12, 9, tzinfo=timezone.utc)
        link = book.create_link("link-1", "INV-1", "stripe", now + timedelta(days=1), now=now)
        event = {"event_id": "evt-1", "token": link["token"], "document_id": "INV-1",
                 "amount": "30.00", "currency": "USD", "fee": "1.00",
                 "status": "succeeded", "provider_reference": "ch-1"}
        book.record_webhook("stripe", event, "valid-signature", now=now)
        company_id = "12345678-1234-4234-8234-123456789abc"
        clearing, fee_account, ar_account = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222", "33333333-3333-4333-8333-333333333333"
        command = book.posting_command("stripe", "evt-1", company_id=company_id,
                                       currency="USD", posted_on=now.date(),
                                       clearing_account_id=clearing,
                                       receivable_account_id=ar_account,
                                       fee_account_id=fee_account)
        native_book = BookView(company_id, "USD", 100, tuple(
            AccountView(account_id, company_id, "USD", 100, kind)
            for account_id, kind in ((clearing, "ASSET"), (fee_account, "EXPENSE"), (ar_account, "ASSET"))))
        validated = validate_posting(command, native_book)
        self.assertEqual(sum(split.value_minor for split in validated.splits), 0)
        self.assertEqual(tuple(split.value_minor for split in validated.splits), (2900, 100, -3000))
        wrong_command = command.__class__(command.command_id, command.company_id, command.posted_on,
                                          command.currency, command.description, command.splits[:-1])
        native_receipt = Receipt(command.command_id, 1, "a" * 64, str(uuid4()))
        with self.assertRaises(PaymentLinkError):
            book.mark_posted("stripe", "evt-1", command=wrong_command,
                             native_receipt=native_receipt, company_id=company_id)
        posted = book.mark_posted("stripe", "evt-1", command=command,
                                  native_receipt=native_receipt, company_id=company_id)
        self.assertEqual(posted["posting_status"], "posted")
        self.assertIs(book.mark_posted("stripe", "evt-1", command=command,
                                       native_receipt=native_receipt, company_id=company_id), posted)

    def test_invalid_signature_scope_expiry_or_excess_payment_does_not_change_invoice(self):
        ar = ArApBook()
        ar.add_document("invoice", "INV-1", "customer-1", "50.00")
        book = PaymentLinkBook(ar, {"stripe": FakeStripeAdapter()})
        now = datetime(2026, 12, 9, tzinfo=timezone.utc)
        link = book.create_link("link-1", "INV-1", "stripe", now + timedelta(hours=1), now=now)
        event = {"event_id": "evt-bad", "token": link["token"], "document_id": "INV-1",
                 "amount": "51.00", "currency": "USD", "fee": "0.00",
                 "status": "succeeded", "provider_reference": "ch-bad"}
        with self.assertRaises(PaymentLinkError):
            book.record_webhook("stripe", event, "wrong-signature", now=now)
        with self.assertRaises(PaymentLinkError):
            book.record_webhook("stripe", {**event, "event_id": "evt-expired"},
                                "valid-signature", now=now + timedelta(hours=2))
        with self.assertRaises(PaymentLinkError):
            book.record_webhook("stripe", event, "valid-signature", now=now)
        self.assertEqual(ar.document_snapshot("INV-1").balance, "50.00")
        self.assertEqual(book.receipts, ())

    def test_event_identity_cannot_be_replayed_with_changed_payment_details(self):
        ar = ArApBook()
        ar.add_document("invoice", "INV-1", "customer-1", "100.00")
        book = PaymentLinkBook(ar, {"stripe": FakeStripeAdapter()})
        now = datetime(2026, 12, 9, tzinfo=timezone.utc)
        link = book.create_link("link-1", "INV-1", "stripe", now + timedelta(days=1), now=now)
        event = {"event_id": "evt-1", "token": link["token"], "document_id": "INV-1",
                 "amount": "25.00", "currency": "USD", "fee": "0.00",
                 "status": "succeeded", "provider_reference": "ch-1"}
        book.record_webhook("stripe", event, "valid-signature", now=now)
        with self.assertRaises(PaymentLinkError):
            book.record_webhook("stripe", {**event, "amount": "30.00"},
                                "valid-signature", now=now)
        self.assertEqual(ar.document_snapshot("INV-1").balance, "75.00")


if __name__ == "__main__":
    unittest.main()
