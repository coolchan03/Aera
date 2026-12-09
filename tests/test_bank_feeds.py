import unittest
from types import MappingProxyType

from aera.bank_feeds import BankFeedBook, BankFeedError, SimpleFinAdapter, PlaidAdapter
from aera.permissions import PermissionDenied, Role, UserPermissions


class BankFeedTests(unittest.TestCase):
    def test_evidence_outputs_are_immutable(self):
        book = BankFeedBook()
        book.grant_consent(provider="simplefin", account_id="bank-1", consent_id="consent-1")
        book.sync(provider="simplefin", account_id="bank-1", consent_id="consent-1",
                  sync_id="sync-1", transactions=[{"id": "tx-1", "amount": "4.00"}])

        comparison = book.compare(provider="simplefin", account_id="bank-1",
                                  consent_id="consent-1", previous_sync_id="sync-1",
                                  transactions=[{"id": "tx-1", "amount": "5.00"}])

        self.assertIsInstance(comparison, MappingProxyType)
        self.assertIsInstance(book.consent_history[0], MappingProxyType)
        with self.assertRaises(TypeError):
            comparison["changed"] = ()
        with self.assertRaises(TypeError):
            book.consent_history[0]["status"] = "tampered"
    def test_named_provider_adapters_normalize_transport_results(self):
        calls = []

        def transport(**request):
            calls.append(request)
            return {"sync_id": "sync-1", "transactions": ()}

        for adapter_class, provider in ((SimpleFinAdapter, "simplefin"), (PlaidAdapter, "plaid")):
            adapter = adapter_class(transport)
            self.assertEqual(adapter.provider, provider)
            self.assertEqual(adapter.fetch(account_id="bank-1", credential="secret")["sync_id"], "sync-1")
        self.assertEqual(calls, [
            {"account_id": "bank-1", "credential": "secret"},
            {"account_id": "bank-1", "credential": "secret"},
        ])

    def test_adapter_sync_routes_credentials_without_retaining_them(self):
        class Adapter:
            provider = "simplefin"

            def __init__(self):
                self.credentials = []

            def fetch(self, *, account_id, credential):
                self.credentials.append(credential)
                return {"sync_id": "sync-1", "transactions": ({"id": "txn-1", "amount": "5.00"},)}

        adapter = Adapter()
        book = BankFeedBook()
        book.grant_consent(provider="simplefin", account_id="bank-1", consent_id="consent-1")
        result = book.sync_adapter(adapter, account_id="bank-1", consent_id="consent-1",
                                   credential="secret-token")
        self.assertEqual(result.sync_id, "sync-1")
        self.assertEqual(adapter.credentials, ["secret-token"])
        self.assertNotIn("secret-token", repr(book.consent_history))

    def test_adapter_sync_authorizes_before_fetching(self):
        class Adapter:
            provider = "simplefin"
            called = False

            def fetch(self, *, account_id, credential):
                self.called = True
                return {"sync_id": "sync-1", "transactions": ()}

        adapter = Adapter()
        book = BankFeedBook()
        book.grant_consent(provider="simplefin", account_id="bank-1", consent_id="consent-1")
        permissions = UserPermissions("bookkeeper", Role.BOOKKEEPER, ("other-company",))
        with self.assertRaises(PermissionDenied):
            book.sync_adapter(adapter, account_id="bank-1", consent_id="consent-1",
                              credential="secret-token", permissions=permissions,
                              company_id="company-1")
        self.assertFalse(adapter.called)

    def test_adapter_sync_requires_consent_before_fetching(self):
        class Adapter:
            provider = "simplefin"
            called = False

            def fetch(self, *, account_id, credential):
                self.called = True
                return {"sync_id": "sync-1", "transactions": ()}

        adapter = Adapter()
        book = BankFeedBook()
        with self.assertRaises(BankFeedError):
            book.sync_adapter(adapter, account_id="bank-1", consent_id="missing",
                              credential="secret-token")
        self.assertFalse(adapter.called)

    def test_identical_sync_retry_is_idempotent(self):
        book = BankFeedBook()
        transactions = ({"id": "txn-1", "amount": "10.00"},)
        book.grant_consent(provider="synthetic", account_id="bank-1", consent_id="consent-1")
        first = book.sync(provider="synthetic", account_id="bank-1", consent_id="consent-1", sync_id="sync-1", transactions=transactions)
        second = book.sync(provider="synthetic", account_id="bank-1", consent_id="consent-1", sync_id="sync-1", transactions=transactions)
        self.assertEqual(first, second)
        self.assertEqual(book.syncs, (first,))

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

    def test_sync_and_compare_normalize_consent_id(self):
        book = BankFeedBook()
        book.grant_consent(provider="synthetic", account_id="bank-1", consent_id=" consent-1 ")
        book.sync(provider="synthetic", account_id="bank-1", consent_id=" consent-1 ", sync_id="sync-1",
                  transactions=())
        result = book.compare(provider="synthetic", account_id="bank-1", consent_id=" consent-1 ",
                              previous_sync_id="sync-1", transactions=())
        self.assertEqual(result, {"added": (), "deleted": (), "changed": ()})
        self.assertEqual(book.discrepancy_history[0]["previous_sync_id"], "sync-1")

    def test_compare_syncs_reports_added_deleted_and_changed_transactions(self):
        book = BankFeedBook()
        book.grant_consent(provider="synthetic", account_id="bank-1", consent_id="consent-1")
        book.sync(provider="synthetic", account_id="bank-1", consent_id="consent-1", sync_id="sync-1",
                  transactions=({"id": "keep", "amount": "1"}, {"id": "delete", "amount": "2"}))
        result = book.compare(
            provider="synthetic", account_id="bank-1", consent_id="consent-1", previous_sync_id="sync-1",
            transactions=({"id": "keep", "amount": "3"}, {"id": "add", "amount": "4"}))
        self.assertEqual(result, {"added": ("add",), "deleted": ("delete",), "changed": ("keep",)})
        self.assertEqual(book.discrepancy_history[0]["deleted"], ("delete",))

    def test_identical_comparison_retry_does_not_duplicate_history(self):
        book = BankFeedBook()
        book.grant_consent(provider="synthetic", account_id="bank-1", consent_id="consent-1")
        book.sync(provider="synthetic", account_id="bank-1", consent_id="consent-1",
                  sync_id="sync-1", transactions=({"id": "keep", "amount": "1"},))
        current = ({"id": "keep", "amount": "2"},)
        first = book.compare(provider="synthetic", account_id="bank-1", consent_id="consent-1",
                             previous_sync_id="sync-1", transactions=current)
        second = book.compare(provider="synthetic", account_id="bank-1", consent_id="consent-1",
                              previous_sync_id="sync-1", transactions=current)
        self.assertEqual(first, second)
        self.assertEqual(len(book.discrepancy_history), 1)

    def test_duplicate_transaction_ids_in_one_sync_are_rejected(self):
        book = BankFeedBook()
        book.grant_consent(provider="synthetic", account_id="bank-1", consent_id="consent-1")
        with self.assertRaises(BankFeedError):
            book.sync(provider="synthetic", account_id="bank-1", consent_id="consent-1", sync_id="sync-1",
                      transactions=({"id": "duplicate", "amount": "1"},
                                    {"id": "duplicate", "amount": "1"}))

    def test_duplicate_transaction_ids_in_comparison_are_rejected(self):
        book = BankFeedBook()
        book.grant_consent(provider="synthetic", account_id="bank-1", consent_id="consent-1")
        book.sync(provider="synthetic", account_id="bank-1", consent_id="consent-1", sync_id="sync-1",
                  transactions=({"id": "one", "amount": "1"},))
        with self.assertRaises(BankFeedError):
            book.compare(provider="synthetic", account_id="bank-1", consent_id="consent-1",
                         previous_sync_id="sync-1", transactions=({"id": "two", "amount": "1"},
                                                                      {"id": "two", "amount": "1"}))

    def test_transaction_id_whitespace_is_canonical_for_retries(self):
        book = BankFeedBook()
        book.grant_consent(provider="synthetic", account_id="bank-1", consent_id="consent-1")
        first = book.sync(provider="synthetic", account_id="bank-1", consent_id="consent-1",
                          sync_id="sync-1", transactions=({"id": " txn-1 ", "amount": "10.00"},))
        second = book.sync(provider="synthetic", account_id="bank-1", consent_id="consent-1",
                           sync_id="sync-1", transactions=({"id": "txn-1", "amount": "10.00"},))
        self.assertEqual(first, second)

    def test_decimal_formatting_is_canonical_for_retries(self):
        book = BankFeedBook()
        book.grant_consent(provider="synthetic", account_id="bank-1", consent_id="consent-1")
        first = book.sync(provider="synthetic", account_id="bank-1", consent_id="consent-1",
                          sync_id="sync-1", transactions=({"id": "txn-1", "amount": "1.00"},))
        second = book.sync(provider="synthetic", account_id="bank-1", consent_id="consent-1",
                           sync_id="sync-1", transactions=({"id": "txn-1", "amount": "1.0"},))
        self.assertEqual(first, second)
        self.assertEqual(first.transactions[0]["amount"], "1")

    def test_synced_transactions_are_immutable_after_hashing(self):
        book = BankFeedBook()
        book.grant_consent(provider="synthetic", account_id="bank-1", consent_id="consent-1")
        source = {"id": "txn-1", "amount": "10.00"}
        sync = book.sync(provider="synthetic", account_id="bank-1", consent_id="consent-1",
                         sync_id="sync-1", transactions=(source,))
        source["amount"] = "999.00"
        self.assertEqual(sync.transactions[0]["amount"], "10")
        with self.assertRaises(TypeError):
            sync.transactions[0]["amount"] = "0.00"

    def test_nested_synced_transaction_values_are_immutable_after_hashing(self):
        book = BankFeedBook()
        book.grant_consent(provider="synthetic", account_id="bank-1", consent_id="consent-1")
        source = {"id": "txn-1", "amount": "10.00", "metadata": {"category": "sales"}}
        sync = book.sync(provider="synthetic", account_id="bank-1", consent_id="consent-1",
                         sync_id="sync-1", transactions=(source,))
        source["metadata"]["category"] = "refund"
        self.assertEqual(sync.transactions[0]["metadata"]["category"], "sales")
        with self.assertRaises(TypeError):
            sync.transactions[0]["metadata"]["category"] = "refund"

    def test_compare_rejects_malformed_sync_identity(self):
        with self.assertRaises(BankFeedError):
            BankFeedBook().compare(provider=None, account_id="bank-1", consent_id="consent-1",
                                    previous_sync_id="sync-1", transactions=())

    def test_statement_reconciliation_ties_balances_and_retains_history(self):
        book = BankFeedBook()
        book.grant_consent(provider="synthetic", account_id="bank-1", consent_id="consent-1")
        book.sync(provider="synthetic", account_id="bank-1", consent_id="consent-1",
                  sync_id="sync-1", transactions=({"id": "deposit", "amount": "25.00"},
                                                   {"id": "fee", "amount": "-5.00"}))
        result = book.reconcile_statement(provider="synthetic", account_id="bank-1",
                                          consent_id="consent-1", sync_id="sync-1",
                                          beginning_balance="100.00", ending_balance="120.00")
        self.assertTrue(result["tied"])
        self.assertEqual(result["transaction_total"], "20.00")
        self.assertEqual(book.statement_history[0]["sync_id"], "sync-1")

    def test_statement_reconciliation_retains_unique_source_evidence(self):
        book = BankFeedBook()
        book.grant_consent(provider="synthetic", account_id="bank-1", consent_id="consent-1")
        book.sync(provider="synthetic", account_id="bank-1", consent_id="consent-1",
                  sync_id="sync-1", transactions=())
        book.sync(provider="synthetic", account_id="bank-1", consent_id="consent-1",
                  sync_id="sync-2", transactions=())
        book.reconcile_statement(provider="synthetic", account_id="bank-1",
                                 consent_id="consent-1", sync_id="sync-1",
                                 beginning_balance="10", ending_balance="10",
                                 statement_source_id="statement-1")
        self.assertEqual(book.statement_history[0]["statement_source_id"], "statement-1")
        with self.assertRaises(BankFeedError):
            book.reconcile_statement(provider="synthetic", account_id="bank-1",
                                     consent_id="consent-1", sync_id="sync-2",
                                     beginning_balance="10", ending_balance="10",
                                     statement_source_id=" statement-1 ")

    def test_statement_reconciliation_retry_is_idempotent_without_source_id(self):
        book = BankFeedBook()
        book.grant_consent(provider="synthetic", account_id="bank-1", consent_id="consent-1")
        book.sync(provider="synthetic", account_id="bank-1", consent_id="consent-1",
                  sync_id="sync-1", transactions=())
        args = dict(provider="synthetic", account_id="bank-1", consent_id="consent-1",
                    sync_id="sync-1", beginning_balance="10.00", ending_balance="10.00")
        first = book.reconcile_statement(**args)
        second = book.reconcile_statement(**{**args, "beginning_balance": "10.0",
                                             "ending_balance": "10.0"})
        self.assertEqual(first, second)
        self.assertEqual(len(book.statement_history), 1)

    def test_statement_reconciliation_retry_is_idempotent_with_source_id(self):
        book = BankFeedBook()
        book.grant_consent(provider="synthetic", account_id="bank-1", consent_id="consent-1")
        book.sync(provider="synthetic", account_id="bank-1", consent_id="consent-1",
                  sync_id="sync-1", transactions=())
        args = dict(provider="synthetic", account_id="bank-1", consent_id="consent-1",
                    sync_id="sync-1", beginning_balance="10", ending_balance="10",
                    statement_source_id="statement-1")
        first = book.reconcile_statement(**args)
        second = book.reconcile_statement(**args)
        self.assertEqual(first, second)
        self.assertEqual(len(book.statement_history), 1)

    def test_statement_reconciliation_rejects_untied_balance(self):
        book = BankFeedBook()
        book.grant_consent(provider="synthetic", account_id="bank-1", consent_id="consent-1")
        book.sync(provider="synthetic", account_id="bank-1", consent_id="consent-1",
                  sync_id="sync-1", transactions=({"id": "deposit", "amount": "25.00"},))
        with self.assertRaises(BankFeedError):
            book.reconcile_statement(provider="synthetic", account_id="bank-1",
                                     consent_id="consent-1", sync_id="sync-1",
                                     beginning_balance="100.00", ending_balance="124.99")

    def test_statement_balances_require_exact_decimal_strings(self):
        book = BankFeedBook()
        book.grant_consent(provider="synthetic", account_id="bank-1", consent_id="consent-1")
        book.sync(provider="synthetic", account_id="bank-1", consent_id="consent-1",
                  sync_id="sync-1", transactions=())
        with self.assertRaises(BankFeedError):
            book.reconcile_statement(provider="synthetic", account_id="bank-1",
                                     consent_id="consent-1", sync_id="sync-1",
                                     beginning_balance=10, ending_balance="10")

    def test_feed_management_honors_company_scope(self):
        permissions = UserPermissions("bookkeeper", Role.BOOKKEEPER, ("company-1",))
        book = BankFeedBook()
        with self.assertRaises(PermissionDenied):
            book.grant_consent(provider="synthetic", account_id="bank-1", consent_id="consent-1",
                               permissions=permissions, company_id="company-2")

    def test_consent_can_be_revoked_and_blocks_future_sync(self):
        book = BankFeedBook()
        book.grant_consent(provider="synthetic", account_id="bank-1", consent_id="consent-1")
        self.assertTrue(book.revoke_consent(provider="synthetic", account_id="bank-1",
                                            consent_id="consent-1"))
        with self.assertRaises(BankFeedError):
            book.sync(provider="synthetic", account_id="bank-1", consent_id="consent-1",
                      sync_id="sync-1", transactions=())

    def test_consent_replacement_requires_revocation_and_retains_history(self):
        book = BankFeedBook()
        book.grant_consent(provider="synthetic", account_id="bank-1", consent_id="consent-1")
        with self.assertRaises(BankFeedError):
            book.grant_consent(provider="synthetic", account_id="bank-1", consent_id="consent-2")
        book.revoke_consent(provider="synthetic", account_id="bank-1", consent_id="consent-1")
        book.grant_consent(provider="synthetic", account_id="bank-1", consent_id="consent-2")
        self.assertEqual([item["status"] for item in book.consent_history],
                         ["granted", "revoked", "granted"])
        self.assertNotIn("consent_id", book.consent_history[0])
        self.assertEqual(len(book.consent_history[0]["consent_fingerprint"]), 64)


if __name__ == "__main__":
    unittest.main()
