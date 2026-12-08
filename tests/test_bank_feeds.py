import unittest

from aera.bank_feeds import BankFeedBook, BankFeedError


class BankFeedTests(unittest.TestCase):
    def test_identical_sync_retry_is_idempotent(self):
        book = BankFeedBook()
        transactions = ({"id": "txn-1", "amount": "10.00"},)
        book.grant_consent(provider="synthetic", account_id="bank-1", consent_id="consent-1")
        first = book.sync(provider="synthetic", account_id="bank-1", consent_id="consent-1", sync_id="sync-1", transactions=transactions)
        second = book.sync(provider="synthetic", account_id="bank-1", consent_id="consent-1", sync_id="sync-1", transactions=transactions)
        self.assertEqual(first, second)

    def test_changed_sync_content_is_rejected(self):
        book = BankFeedBook()
        book.grant_consent(provider="synthetic", account_id="bank-1", consent_id="consent-1")
        book.sync(provider="synthetic", account_id="bank-1", consent_id="consent-1", sync_id="sync-1",
                  transactions=({"id": "txn-1", "amount": "10.00"},))
        with self.assertRaises(BankFeedError):
            book.sync(provider="synthetic", account_id="bank-1", consent_id="consent-1", sync_id="sync-1",
                      transactions=({"id": "txn-1", "amount": "11.00"},))

    def test_sync_requires_matching_consent(self):
        with self.assertRaises(BankFeedError):
            BankFeedBook().sync(provider="synthetic", account_id="bank-1", consent_id="missing",
                                sync_id="sync-1", transactions=())


if __name__ == "__main__":
    unittest.main()
