import unittest
from decimal import Decimal as D

from aera.feeds import (Consent, Credential, FeedError, FeedTransaction, sync_feed)


class FakeAdapter:
    """Test-only adapter; stands in for a provider behind the common interface."""
    def __init__(self, transactions):
        self.transactions, self.calls, self.seen_secret = transactions, 0, None

    def fetch(self, credential, since):
        self.calls += 1
        self.seen_secret = credential.reveal()
        return list(self.transactions)


def tx(pid, amount="10.00", description="Synthetic", date="2026-01-05"):
    return FeedTransaction(pid, date, D(amount), description)


CONSENT = Consent(provider="synthetic-provider", granted_by="owner", scope="read-transactions")
CRED = Credential("synthetic-provider", "SECRET-TOKEN-123")


class BankFeedTests(unittest.TestCase):
    def test_first_sync_returns_all_transactions_as_new(self):
        r = sync_feed(FakeAdapter([tx("p1"), tx("p2")]), CRED, CONSENT, known={}, since="2026-01-01")
        self.assertEqual([t.provider_id for t in r.new], ["p1", "p2"])
        self.assertEqual((r.duplicates, r.changed), ((), ()))

    def test_repeat_sync_is_idempotent(self):
        adapter = FakeAdapter([tx("p1"), tx("p2")])
        first = sync_feed(adapter, CRED, CONSENT, {}, "2026-01-01")
        second = sync_feed(adapter, CRED, CONSENT, first.known, "2026-01-01")
        self.assertEqual((second.new, second.changed), ((), ()))
        self.assertEqual([t.provider_id for t in second.duplicates], ["p1", "p2"])
        self.assertEqual(second.known, first.known)

    def test_a_provider_record_whose_content_changed_is_flagged_not_overwritten(self):
        first = sync_feed(FakeAdapter([tx("p1", "10.00")]), CRED, CONSENT, {}, "2026-01-01")
        second = sync_feed(FakeAdapter([tx("p1", "12.00")]), CRED, CONSENT, first.known, "2026-01-01")
        self.assertEqual([t.provider_id for t in second.changed], ["p1"])
        self.assertEqual(second.known["p1"], first.known["p1"])  # original retained until reviewed

    def test_sync_without_matching_consent_is_refused_and_adapter_never_called(self):
        adapter = FakeAdapter([tx("p1")])
        for consent in (None, Consent("other-provider", "owner", "read-transactions"),
                        Consent("synthetic-provider", "owner", "payments")):
            with self.subTest(consent=consent), self.assertRaises(FeedError):
                sync_feed(adapter, CRED, consent, {}, "2026-01-01")
        self.assertEqual(adapter.calls, 0)

    def test_credential_never_appears_in_repr_str_or_error_text(self):
        self.assertNotIn("SECRET-TOKEN-123", repr(CRED))
        self.assertNotIn("SECRET-TOKEN-123", str(CRED))
        with self.assertRaises(FeedError) as cm:
            sync_feed(FakeAdapter([]), CRED, None, {}, "2026-01-01")
        self.assertNotIn("SECRET-TOKEN-123", str(cm.exception))

    def test_adapter_receives_the_secret_only_through_reveal(self):
        adapter = FakeAdapter([])
        sync_feed(adapter, CRED, CONSENT, {}, "2026-01-01")
        self.assertEqual(adapter.seen_secret, "SECRET-TOKEN-123")

    def test_credential_for_a_different_provider_is_refused(self):
        with self.assertRaises(FeedError):
            sync_feed(FakeAdapter([]), Credential("other", "x"), CONSENT, {}, "2026-01-01")

    def test_duplicate_ids_within_one_response_are_rejected(self):
        with self.assertRaises(FeedError):
            sync_feed(FakeAdapter([tx("p1"), tx("p1")]), CRED, CONSENT, {}, "2026-01-01")

    def test_float_amounts_are_rejected(self):
        with self.assertRaises(FeedError):
            FeedTransaction("p1", "2026-01-05", 1.5, "x")


if __name__ == "__main__":
    unittest.main()
