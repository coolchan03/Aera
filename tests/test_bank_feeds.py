import unittest

from aera.bank_feeds import BankFeedBook, BankFeedError


class BankFeedTests(unittest.TestCase):
    def test_identical_sync_retry_is_idempotent(self):
        book = BankFeedBook()
        transactions = ({"id": "txn-1", "amount": "10.00"},)
        first = book.sync(provider="synthetic", account_id="bank-1", sync_id="sync-1", transactions=transactions)
        second = book.sync(provider="synthetic", account_id="bank-1", sync_id="sync-1", transactions=transactions)
        self.assertEqual(first, second)

    def test_changed_sync_content_is_rejected(self):
        book = BankFeedBook()
        book.sync(provider="synthetic", account_id="bank-1", sync_id="sync-1",
                  transactions=({"id": "txn-1", "amount": "10.00"},))
        with self.assertRaises(BankFeedError):
            book.sync(provider="synthetic", account_id="bank-1", sync_id="sync-1",
                      transactions=({"id": "txn-1", "amount": "11.00"},))


if __name__ == "__main__":
    unittest.main()
