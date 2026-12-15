import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import MappingProxyType
from uuid import UUID

from aera.bank_feeds import (BankFeedBook, BankFeedError, SimpleFinAdapter, PlaidAdapter,
                             SQLiteBankFeedSyncStore)
from aera.models import AccountView, BookView
from aera.permissions import PermissionDenied, Role, UserPermissions
from aera.storage import Receipt
from aera.validation import validate_posting


class BankFeedTests(unittest.TestCase):
    def test_sync_batches_survive_restart_and_retries_remain_idempotent(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "feed.sqlite"
            first = BankFeedBook(sync_store=SQLiteBankFeedSyncStore(path))
            first.grant_consent(provider="simplefin", account_id="bank-1", consent_id="consent-1")
            source = ({"id": "tx-1", "amount": "-18.40", "payee": "Stationery"},)
            initial = first.sync(provider="simplefin", account_id="bank-1",
                                 consent_id="consent-1", sync_id="sync-1",
                                 transactions=source)

            restarted = BankFeedBook(sync_store=SQLiteBankFeedSyncStore(path))
            restarted.grant_consent(provider="simplefin", account_id="bank-1",
                                    consent_id="consent-1")
            retry = restarted.sync(provider="simplefin", account_id="bank-1",
                                   consent_id="consent-1", sync_id="sync-1",
                                   transactions=source)

            self.assertEqual(retry, initial)
            self.assertEqual(len(restarted.syncs), 1)
            self.assertEqual(restarted.review_queue(provider="simplefin", account_id="bank-1",
                                                    sync_id="sync-1")[0]["source_transaction"]["payee"],
                             "Stationery")
            with self.assertRaises(BankFeedError):
                restarted.sync(provider="simplefin", account_id="bank-1",
                               consent_id="consent-1", sync_id="sync-1",
                               transactions=({"id": "tx-1", "amount": "-20.00"},))

    def test_classification_history_survives_restart_without_reopening_review(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "feed.sqlite"
            first = BankFeedBook(sync_store=SQLiteBankFeedSyncStore(path))
            first.grant_consent(provider="simplefin", account_id="bank-1", consent_id="consent-1")
            first.sync(provider="simplefin", account_id="bank-1", consent_id="consent-1",
                       sync_id="sync-1", transactions=({"id": "tx-1", "amount": "-18.40"},))
            reviewed = first.review_transaction(
                provider="simplefin", account_id="bank-1", sync_id="sync-1",
                transaction_id="tx-1", vendor_id="vendor-1", category_id="supplies",
                ledger_account_id="expense-1", reviewer_id="reviewer-1", review_id="review-1")

            restarted = BankFeedBook(sync_store=SQLiteBankFeedSyncStore(path))
            queue = restarted.review_queue(provider="simplefin", account_id="bank-1", sync_id="sync-1")

            self.assertEqual(queue, (reviewed,))
            self.assertEqual(restarted.classification_history, (reviewed,))
            with self.assertRaises(BankFeedError):
                restarted.review_transaction(
                    provider="simplefin", account_id="bank-1", sync_id="sync-1",
                    transaction_id="tx-1", vendor_id="vendor-1", category_id="travel",
                    ledger_account_id="expense-1", reviewer_id="reviewer-2", review_id="review-1")

    def test_posting_receipt_state_survives_restart(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "feed.sqlite"
            first = BankFeedBook(sync_store=SQLiteBankFeedSyncStore(path))
            first.grant_consent(provider="simplefin", account_id="bank-1", consent_id="consent-1")
            first.sync(provider="simplefin", account_id="bank-1", consent_id="consent-1",
                       sync_id="sync-1", transactions=({"id": "tx-1", "amount": "-18.40",
                                                         "date": "2026-12-09"},))
            reviewed = first.review_transaction(
                provider="simplefin", account_id="bank-1", sync_id="sync-1",
                transaction_id="tx-1", vendor_id="vendor-1", category_id="supplies",
                ledger_account_id="22222222-2222-4222-8222-222222222222",
                reviewer_id="reviewer-1", review_id="review-1")
            command = first.posting_command(
                provider="simplefin", account_id="bank-1", sync_id="sync-1", transaction_id="tx-1",
                company_id="12345678-1234-4234-8234-123456789abc", currency="USD",
                bank_ledger_account_id="11111111-1111-4111-8111-111111111111")
            posted = first.mark_posted(
                provider="simplefin", account_id="bank-1", sync_id="sync-1", transaction_id="tx-1",
                source_hash=reviewed["source_hash"], review_id="review-1",
                receipt=Receipt(command.command_id, 1, "a" * 64,
                                "87654321-4321-4321-8321-123456789abc"),
                company_id="12345678-1234-4234-8234-123456789abc", currency="USD",
                bank_ledger_account_id="11111111-1111-4111-8111-111111111111")

            restarted = BankFeedBook(sync_store=SQLiteBankFeedSyncStore(path))
            queue = restarted.review_queue(provider="simplefin", account_id="bank-1", sync_id="sync-1")

            self.assertEqual(queue[0], posted)
            self.assertEqual(queue[0]["posting_receipt_id"], command.command_id)
            self.assertEqual(len(restarted.classification_history), 2)

    def test_reconciliation_history_survives_restart(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "feed.sqlite"
            first = BankFeedBook(sync_store=SQLiteBankFeedSyncStore(path))
            first.grant_consent(provider="simplefin", account_id="bank-1", consent_id="consent-1")
            first.sync(provider="simplefin", account_id="bank-1", consent_id="consent-1",
                       sync_id="sync-1", transactions=({"id": "tx-1", "amount": "4.00"},))
            statement = first.reconcile_statement(
                provider="simplefin", account_id="bank-1", consent_id="consent-1",
                sync_id="sync-1", beginning_balance="10", ending_balance="14",
                statement_source_id="statement-1")

            restarted = BankFeedBook(sync_store=SQLiteBankFeedSyncStore(path))
            restarted.grant_consent(provider="simplefin", account_id="bank-1", consent_id="consent-1")
            self.assertEqual(restarted.statement_history, (statement,))
            self.assertEqual(restarted.reconcile_statement(
                provider="simplefin", account_id="bank-1", consent_id="consent-1",
                sync_id="sync-1", beginning_balance="10.0", ending_balance="14.0",
                statement_source_id="statement-1"), statement)
            with self.assertRaises(BankFeedError):
                restarted.reconcile_statement(
                    provider="simplefin", account_id="bank-1", consent_id="consent-1",
                    sync_id="sync-1", beginning_balance="11", ending_balance="15",
                    statement_source_id="statement-1")

    def test_discrepancy_history_survives_restart_and_comparison_retry_is_idempotent(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "feed.sqlite"
            first = BankFeedBook(sync_store=SQLiteBankFeedSyncStore(path))
            first.grant_consent(provider="simplefin", account_id="bank-1", consent_id="consent-1")
            first.sync(provider="simplefin", account_id="bank-1", consent_id="consent-1",
                       sync_id="sync-1", transactions=({"id": "tx-1", "amount": "4.00"},))
            result = first.compare(provider="simplefin", account_id="bank-1", consent_id="consent-1",
                                   previous_sync_id="sync-1",
                                   transactions=({"id": "tx-1", "amount": "5.00"},))

            restarted = BankFeedBook(sync_store=SQLiteBankFeedSyncStore(path))
            restarted.grant_consent(provider="simplefin", account_id="bank-1", consent_id="consent-1")

            self.assertEqual(restarted.discrepancy_history[0]["changed"], ("tx-1",))
            self.assertEqual(restarted.compare(provider="simplefin", account_id="bank-1",
                                               consent_id="consent-1", previous_sync_id="sync-1",
                                               transactions=({"id": "tx-1", "amount": "5.00"},)), result)
            self.assertEqual(len(restarted.discrepancy_history), 1)

    def test_reviewed_bank_row_builds_stable_journal_and_marks_only_verified_posting(self):
        book = BankFeedBook()
        book.grant_consent(provider="simplefin", account_id="bank-1", consent_id="consent-1")
        book.sync(provider="simplefin", account_id="bank-1", consent_id="consent-1",
                  sync_id="sync-1", transactions=({"id": "tx-1", "amount": "-42.50",
                  "date": "2026-12-07", "payee": "Office Supply Co"},))
        book.review_transaction(provider="simplefin", account_id="bank-1", sync_id="sync-1",
                                transaction_id="tx-1", vendor_id="vendor-1",
                                category_id="supplies", ledger_account_id="22222222-2222-4222-8222-222222222222",
                                reviewer_id="user-1", review_id="review-1")
        command = book.posting_command(provider="simplefin", account_id="bank-1", sync_id="sync-1",
                                       transaction_id="tx-1", company_id="12345678-1234-4234-8234-123456789abc",
                                       currency="USD", bank_ledger_account_id="11111111-1111-4111-8111-111111111111")
        retry = book.posting_command(provider="simplefin", account_id="bank-1", sync_id="sync-1",
                                     transaction_id="tx-1", company_id="12345678-1234-4234-8234-123456789abc",
                                     currency="USD", bank_ledger_account_id="11111111-1111-4111-8111-111111111111")
        self.assertEqual(command.command_id, retry.command_id)
        self.assertTrue(UUID(command.command_id).int)
        validated = validate_posting(command, BookView(
            "12345678-1234-4234-8234-123456789abc", "USD", 100, (
                AccountView("11111111-1111-4111-8111-111111111111", "12345678-1234-4234-8234-123456789abc",
                            "USD", 100, "ASSET"),
                AccountView("22222222-2222-4222-8222-222222222222", "12345678-1234-4234-8234-123456789abc",
                            "USD", 100, "EXPENSE"))))
        self.assertEqual(sum(split.value_minor for split in validated.splits), 0)
        self.assertEqual(tuple((split.account_id, split.value) for split in command.splits),
                         (("11111111-1111-4111-8111-111111111111", "-42.5"),
                          ("22222222-2222-4222-8222-222222222222", "42.5")))
        receipt = Receipt(command.command_id, 1, "a" * 64,
                          "87654321-4321-4321-8321-123456789abc")
        with self.assertRaises(BankFeedError):
            book.mark_posted(provider="simplefin", account_id="bank-1", sync_id="sync-1",
                             transaction_id="tx-1", source_hash="bad", review_id="review-1",
                             receipt=receipt,
                             company_id="12345678-1234-4234-8234-123456789abc", currency="USD",
                             bank_ledger_account_id="11111111-1111-4111-8111-111111111111")
        posted = book.mark_posted(provider="simplefin", account_id="bank-1", sync_id="sync-1",
                                  transaction_id="tx-1", source_hash=book.review_queue(
                                      provider="simplefin", account_id="bank-1", sync_id="sync-1")[0]["source_hash"],
                                  review_id="review-1", receipt=receipt,
                                  company_id="12345678-1234-4234-8234-123456789abc", currency="USD",
                                  bank_ledger_account_id="11111111-1111-4111-8111-111111111111")
        self.assertEqual(posted["posting_status"], "posted")
        self.assertEqual(posted["posting_receipt_id"], command.command_id)
        self.assertEqual(book.review_queue(provider="simplefin", account_id="bank-1",
                                           sync_id="sync-1")[0]["posting_status"], "posted")
        self.assertIs(book.mark_posted(provider="simplefin", account_id="bank-1", sync_id="sync-1",
                                       transaction_id="tx-1", source_hash=posted["source_hash"],
                                       review_id="review-1", receipt=receipt,
                                       company_id="12345678-1234-4234-8234-123456789abc", currency="USD",
                                       bank_ledger_account_id="11111111-1111-4111-8111-111111111111"), posted)
        with self.assertRaises(BankFeedError):
            book.review_transaction(provider="simplefin", account_id="bank-1", sync_id="sync-1",
                                    transaction_id="tx-1", vendor_id="vendor-1",
                                    category_id="supplies", ledger_account_id="22222222-2222-4222-8222-222222222222",
                                    reviewer_id="user-2", review_id="review-2")

    def test_bank_feed_posting_command_requires_review_and_valid_source_date(self):
        book = BankFeedBook()
        book.grant_consent(provider="simplefin", account_id="bank-1", consent_id="consent-1")
        book.sync(provider="simplefin", account_id="bank-1", consent_id="consent-1",
                  sync_id="sync-1", transactions=({"id": "tx-1", "amount": "1.00",
                  "date": "not-a-date"},))
        with self.assertRaises(BankFeedError):
            book.posting_command(provider="simplefin", account_id="bank-1", sync_id="sync-1",
                                 transaction_id="tx-1", company_id="12345678-1234-4234-8234-123456789abc",
                                 currency="USD", bank_ledger_account_id="11111111-1111-4111-8111-111111111111")

    def test_synced_transaction_waits_for_vendor_category_review_and_preserves_bank_source(self):
        book = BankFeedBook()
        book.grant_consent(provider="simplefin", account_id="bank-1", consent_id="consent-1")
        source = {"id": "tx-1", "amount": "-42.50", "date": "2026-12-07",
                  "payee": "Office Supply Co", "memo": "Paper and toner",
                  "metadata": {"bank_category": "supplies"}}
        book.sync(provider="simplefin", account_id="bank-1", consent_id="consent-1",
                  sync_id="sync-1", transactions=(source,))

        pending = book.review_queue(provider="simplefin", account_id="bank-1", sync_id="sync-1")
        self.assertEqual(pending[0]["status"], "needs_review")
        self.assertEqual(pending[0]["source_transaction"]["payee"], "Office Supply Co")
        self.assertIsNone(pending[0]["vendor_id"])
        from aera.rules import rule_from_dict
        rule = rule_from_dict({
            "rule_id": "office", "name": "Office purchases", "priority": 1,
            "conditions": [{"field": "description", "operator": "contains", "value": "office"},
                           {"field": "direction", "operator": "equals", "value": "out"}],
            "actions": {"vendor": "Office Supply Co", "category_account_id": "expense-1"}})
        queue = dict(provider="simplefin", account_id="bank-1", sync_id="sync-1")
        suggestion = book.review_queue(**queue, rules=(rule,))[0]
        self.assertEqual(suggestion["matched_rule_ids"], ("office",))
        self.assertEqual(suggestion["proposal"], {"vendor": "Office Supply Co",
                                                  "category_account_id": "expense-1"})
        self.assertEqual(suggestion["status"], "needs_review")
        self.assertIsNone(suggestion["ledger_account_id"])
        self.assertEqual(book.review_queue(**queue), pending)
        reviewed = book.review_transaction(
            provider="simplefin", account_id="bank-1",
            sync_id="sync-1", transaction_id="tx-1", vendor_id="vendor-1",
            category_id="office-supplies", ledger_account_id="expense-1", reviewer_id="user-1",
            review_id="review-1")

        self.assertEqual(reviewed["status"], "reviewed")
        self.assertEqual(reviewed["source_transaction"]["amount"], "-42.5")
        self.assertEqual(book.review_queue(**queue, rules=(rule,)), (reviewed,))
        book.sync(provider="simplefin", account_id="bank-1", consent_id="consent-1",
                  sync_id="missing-details", transactions=({"id": "tx-blank", "amount": "-1"},))
        manual = book.review_queue(provider="simplefin", account_id="bank-1",
                                   sync_id="missing-details", rules=(rule,))[0]
        self.assertEqual(manual["status"], "needs_review")
        self.assertNotIn("proposal", manual)
        self.assertIn("Review manually", manual["rule_explanation"])
        self.assertEqual(reviewed["category_id"], "office-supplies")
        self.assertEqual(reviewed["ledger_account_id"], "expense-1")
        self.assertEqual(reviewed["posting_status"], "not_posted")
        self.assertEqual(book.review_queue(provider="simplefin", account_id="bank-1",
                                           sync_id="sync-1")[0], reviewed)
        retried = book.review_transaction(
            provider="simplefin", account_id="bank-1",
            sync_id="sync-1", transaction_id="tx-1", vendor_id="vendor-1",
            category_id="office-supplies", ledger_account_id="expense-1", reviewer_id="user-1",
            review_id="review-1")
        self.assertIs(retried, reviewed)
        self.assertEqual(len(book.classification_history), 1)
        with self.assertRaises(BankFeedError):
            book.review_transaction(
                provider="simplefin", account_id="bank-1",
                sync_id="sync-1", transaction_id="tx-1", vendor_id="vendor-1",
                category_id="travel", ledger_account_id="expense-1", reviewer_id="user-1",
                review_id="review-1")
        corrected = book.review_transaction(
            provider="simplefin", account_id="bank-1",
            sync_id="sync-1", transaction_id="tx-1", vendor_id="vendor-1",
            category_id="office-supplies", ledger_account_id="expense-1", reviewer_id="user-2",
            review_id="review-2")
        self.assertEqual(corrected["reviewer_id"], "user-2")
        self.assertEqual(len(book.classification_history), 2)

        book.sync(provider="simplefin", account_id="bank-1", consent_id="consent-1",
                  sync_id="sync-2", transactions=(source,))
        repeated_row = book.review_queue(provider="simplefin", account_id="bank-1", sync_id="sync-2")[0]
        self.assertEqual(repeated_row["status"], "reviewed")
        self.assertEqual(repeated_row["sync_id"], "sync-2")
        self.assertEqual(repeated_row["classification_sync_id"], "sync-1")

        book.sync(provider="simplefin", account_id="bank-1", consent_id="consent-1",
                  sync_id="sync-3", transactions=({**source, "memo": "Corrected memo"},))
        changed_source = book.review_queue(provider="simplefin", account_id="bank-1", sync_id="sync-3")
        self.assertEqual(changed_source[0]["status"], "needs_review")
        self.assertEqual(changed_source[0]["source_transaction"]["memo"], "Corrected memo")

    def test_bank_row_review_enforces_company_scope_and_reviewer_role(self):
        book = BankFeedBook()
        book.grant_consent(provider="simplefin", account_id="bank-1", consent_id="consent-1")
        book.sync(provider="simplefin", account_id="bank-1", consent_id="consent-1",
                  sync_id="sync-1", transactions=({"id": "tx-1", "amount": "-4.00"},))
        viewer = UserPermissions("viewer-1", Role.VIEWER, ("company-1",))
        self.assertEqual(len(book.review_queue(provider="simplefin", account_id="bank-1",
                                               sync_id="sync-1", permissions=viewer,
                                               company_id="company-1")), 1)
        with self.assertRaises(PermissionDenied):
            book.review_transaction(
                provider="simplefin", account_id="bank-1",
                sync_id="sync-1", transaction_id="tx-1", vendor_id="vendor-1",
                category_id="supplies", ledger_account_id="expense-1", reviewer_id="viewer-1",
                review_id="review-1", permissions=viewer, company_id="company-1")
        accountant = UserPermissions("acct-1", Role.ACCOUNTANT, ("company-1",))
        reviewed = book.review_transaction(
            provider="simplefin", account_id="bank-1",
            sync_id="sync-1", transaction_id="tx-1", vendor_id="vendor-1",
            category_id="supplies", ledger_account_id="expense-1", reviewer_id="acct-1",
            review_id="review-1", permissions=accountant, company_id="company-1")
        self.assertEqual(reviewed["status"], "reviewed")

    def test_saved_bank_rows_remain_reviewable_after_feed_consent_is_revoked(self):
        book = BankFeedBook()
        book.grant_consent(provider="simplefin", account_id="bank-1", consent_id="consent-1")
        book.sync(provider="simplefin", account_id="bank-1", consent_id="consent-1",
                  sync_id="sync-1", transactions=({"id": "tx-1", "amount": "-12.00"},))
        book.revoke_consent(provider="simplefin", account_id="bank-1", consent_id="consent-1")
        reviewed = book.review_transaction(
            provider="simplefin", account_id="bank-1", sync_id="sync-1", transaction_id="tx-1",
            vendor_id="vendor-1", category_id="meals", ledger_account_id="expense-1",
            reviewer_id="user-1", review_id="review-1")
        self.assertEqual(reviewed["status"], "reviewed")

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

    def test_sync_changes_identify_posted_rows_and_stale_reconciliation(self):
        book = BankFeedBook()
        book.grant_consent(provider="synthetic", account_id="bank-1", consent_id="consent-1")
        book.sync(provider="synthetic", account_id="bank-1", consent_id="consent-1",
                  sync_id="sync-1", transactions=({"id": "posted", "amount": "-4.00",
                                                   "date": "2026-12-07"},
                                                   {"id": "deleted", "amount": "-2.00",
                                                    "date": "2026-12-07"}))
        book.review_transaction(provider="synthetic", account_id="bank-1", sync_id="sync-1",
                                transaction_id="posted", vendor_id="vendor-1",
                                category_id="supplies", ledger_account_id="expense-1",
                                reviewer_id="user-1", review_id="review-1")
        command = book.posting_command(
            provider="synthetic", account_id="bank-1", sync_id="sync-1",
            transaction_id="posted", company_id="12345678-1234-4234-8234-123456789abc",
            currency="USD", bank_ledger_account_id="11111111-1111-4111-8111-111111111111")
        source_hash = book.review_queue(provider="synthetic", account_id="bank-1",
                                        sync_id="sync-1")[1]["source_hash"]
        receipt = Receipt(command.command_id, 1, "a" * 64,
                          "87654321-4321-4321-8321-123456789abc")
        book.mark_posted(
            provider="synthetic", account_id="bank-1", sync_id="sync-1",
            transaction_id="posted", source_hash=source_hash, review_id="review-1",
            receipt=receipt, company_id="12345678-1234-4234-8234-123456789abc",
            currency="USD", bank_ledger_account_id="11111111-1111-4111-8111-111111111111")
        book.reconcile_statement(provider="synthetic", account_id="bank-1", consent_id="consent-1",
                                 sync_id="sync-1", beginning_balance="10.00", ending_balance="4.00",
                                 statement_source_id="statement-1")

        book.compare(provider="synthetic", account_id="bank-1", consent_id="consent-1",
                     previous_sync_id="sync-1",
                     transactions=({"id": "posted", "amount": "-5.00",
                                    "date": "2026-12-07"},))

        discrepancy = book.discrepancy_history[-1]
        self.assertEqual(discrepancy["posted_transaction_ids"], ("posted",))
        self.assertEqual(discrepancy["reconciled_statement_ids"], ("statement-1",))
        self.assertEqual(discrepancy["reconciled_statement_count"], 1)

    def test_changed_sync_counts_reconciled_statement_without_source_id(self):
        book = BankFeedBook()
        book.grant_consent(provider="synthetic", account_id="bank-1", consent_id="consent-1")
        book.sync(provider="synthetic", account_id="bank-1", consent_id="consent-1",
                  sync_id="sync-1", transactions=({"id": "tx-1", "amount": "-4.00"},))
        book.reconcile_statement(provider="synthetic", account_id="bank-1", consent_id="consent-1",
                                 sync_id="sync-1", beginning_balance="10.00", ending_balance="6.00")

        book.compare(provider="synthetic", account_id="bank-1", consent_id="consent-1",
                     previous_sync_id="sync-1", transactions=())

        discrepancy = book.discrepancy_history[-1]
        self.assertEqual(discrepancy["reconciled_statement_count"], 1)
        self.assertEqual(discrepancy["reconciled_statement_ids"], ())

    def test_identical_sync_comparison_does_not_mark_statement_stale(self):
        book = BankFeedBook()
        book.grant_consent(provider="synthetic", account_id="bank-1", consent_id="consent-1")
        transactions = ({"id": "tx-1", "amount": "-4.00"},)
        book.sync(provider="synthetic", account_id="bank-1", consent_id="consent-1",
                  sync_id="sync-1", transactions=transactions)
        book.reconcile_statement(provider="synthetic", account_id="bank-1", consent_id="consent-1",
                                 sync_id="sync-1", beginning_balance="10.00", ending_balance="6.00",
                                 statement_source_id="statement-1")

        book.compare(provider="synthetic", account_id="bank-1", consent_id="consent-1",
                     previous_sync_id="sync-1", transactions=transactions)

        self.assertEqual(book.discrepancy_history[-1]["reconciled_statement_ids"], ())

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
