import unittest
from datetime import datetime, timedelta, timezone
from types import MappingProxyType

from aera.ar_ap import ArApBook
from aera.payment_links import PaymentLinkBook, PaymentLinkError, VerifiedPaymentEvent


class FakeStripeAdapter:
    provider = "stripe"

    def create_checkout(self, *, token, link_id, document_id, amount, currency, expires_at):
        return f"https://checkout.example/{token}"

    def verify_webhook(self, payload, signature):
        if signature != "valid-signature":
            raise ValueError("invalid signature")
        return VerifiedPaymentEvent(**payload)


class PaymentLinkTests(unittest.TestCase):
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
        self.assertEqual(second["status"], "applied")
        self.assertEqual(ar.document_snapshot("INV-1").balance, "0.00")
        self.assertEqual(book.links[0]["status"], "paid")
        self.assertEqual(len(book.receipts), 2)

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
