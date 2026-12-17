import unittest
from decimal import Decimal

from aera.bank_adapters import (FakeFeedAdapter, FeedTransaction, PlaidAdapter,
                                SimpleFinAdapter, SyncLedger, AdapterError)


def tx(eid, amount="10.00"):
    return FeedTransaction(external_id=eid, posted_on="2026-03-02",
                           amount=Decimal(amount), description="synthetic")


class FakeAdapterTests(unittest.TestCase):
    def test_fake_adapter_returns_configured_transactions(self):
        adapter = FakeFeedAdapter([tx("a"), tx("b", "-3.50")])
        got = adapter.fetch("acct-1", since="2026-03-01")
        self.assertEqual([t.external_id for t in got], ["a", "b"])
        self.assertEqual(got[1].amount, Decimal("-3.50"))

    def test_feed_transaction_rejects_float_amount(self):
        with self.assertRaises(AdapterError):
            FeedTransaction("x", "2026-03-02", 10.0, "bad")


class SyncIdempotenceTests(unittest.TestCase):
    def test_repeat_sync_returns_only_new_transactions(self):
        ledger = SyncLedger()
        first = ledger.merge([tx("a"), tx("b")])
        second = ledger.merge([tx("a"), tx("b"), tx("c")])
        self.assertEqual([t.external_id for t in first], ["a", "b"])
        self.assertEqual([t.external_id for t in second], ["c"])

    def test_duplicate_ids_inside_one_batch_are_collapsed(self):
        self.assertEqual(len(SyncLedger().merge([tx("a"), tx("a")])), 1)


class NetworkAdaptersAreNotImplementedTests(unittest.TestCase):
    def test_simplefin_and_plaid_fetch_fail_closed(self):
        for adapter in (SimpleFinAdapter(access_ref="secret-ref"), PlaidAdapter(access_ref="secret-ref")):
            with self.subTest(adapter=adapter.name), self.assertRaises(NotImplementedError):
                adapter.fetch("acct-1", since="2026-03-01")

    def test_token_reference_is_not_shown_in_repr(self):
        token = "synthetic-token-value"
        adapter = SimpleFinAdapter(access_ref=token)
        self.assertNotIn(token, repr(adapter))
        self.assertNotIn(token, str(adapter))
