"""Edits and deletes of a posting that a saved bank line points to. The service reports those bank lines (for the
warning shown before confirmation) and records them in the audit entry, so a later reconciliation can explain the
line. Nothing is refused for this reason. Synthetic data; the ledger is a controlled test double, not GnuCash."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from uuid import uuid4

from aera import bank_review
from aera.company import CompanyService
from aera.company_records import load_state
from aera.feeds import Consent, Credential, FeedTransaction
from aera.models import SplitInput
from aera.postings import read_postings
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine
from tests.test_linked_document_edits import INVOICE_TXN, OTHER_TXN, _transaction
from tests.test_reconcile_retry import ReplayLedger, FakeAdapter

BANK = DemoEngine.BANK
INCOME = DemoEngine.INCOME
CONSENT = Consent(provider="synthetic-provider", granted_by="owner", scope="read-transactions")
CRED = Credential("synthetic-provider", "SYNTHETIC-SECRET")
REASON = "Synthetic correction"


class _SetupMixin(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "linked-bank.aera"
        self.engine = ReplayLedger([_transaction(OTHER_TXN, "2026-03-03", "Synthetic plain receipt", 500)])
        self.service = CompanyService(self.engine)
        self.service.create(self.path, name="Synthetic linked bank lines")
        self.store = CompanyStore(self.path)
        bank_review.sync_into_company(self.store, adapter=FakeAdapter([
            FeedTransaction("p1", "2026-03-02", D("-10.00"), "Synthetic payee")]),
            credential=CRED, consent=CONSENT, since="2026-01-01", bank_account_id=BANK)
        bank_review.categorise(self.store, "p1", INCOME, {INCOME})
        bank_review.post_line(self.store, self.service, "p1", actor="synthetic-test")
        (self.posting,) = read_postings(self.store)
        self.native_id = self.posting["native_transaction_id"]

    def _generation(self):
        return self.store.read().generation

    def _audit(self):
        return load_state(self.store).get("audit") or []

    def _delete(self, transaction_id=None):
        return self.service.delete_transaction(
            self.path, command_id=str(uuid4()), transaction_id=transaction_id or self.native_id, reason=REASON,
            expected_generation=self._generation(), actor="synthetic-owner", approved=True)


class LinkedBankLineTests(_SetupMixin):
    def test_bank_lines_for_a_posting_are_reported_before_any_change(self):
        lines = self.service.bank_lines_for_transaction(self.path, self.native_id)
        self.assertEqual([line["provider_id"] for line in lines], ["p1"])
        self.assertEqual(lines[0]["command_id"], self.posting["command_id"])
        self.assertEqual(lines[0]["amount"], "-10.00")

    def test_a_transaction_without_a_bank_line_reports_none(self):
        self.assertEqual(self.service.bank_lines_for_transaction(self.path, OTHER_TXN), [])

    def test_delete_is_not_refused_and_the_audit_entry_names_the_bank_line(self):
        self._delete()
        (entry,) = self._audit()
        self.assertEqual(entry["action"], "delete")
        self.assertEqual(entry["linked_bank_lines"], [{"provider_id": "p1",
                                                       "command_id": self.posting["command_id"]}])
        self.assertEqual(self.service.bank_lines_for_transaction(self.path, self.native_id), [])

    def test_delete_leaves_the_bank_line_in_place(self):
        self._delete()
        line = bank_review.read_book(self.store).line("p1")
        self.assertEqual(line.status, "posted")
        self.assertEqual(line.command_id, self.posting["command_id"])

    def test_edit_records_the_bank_line_in_the_audit_entry(self):
        self.service.edit_transaction(
            self.path, command_id=str(uuid4()), transaction_id=self.native_id, description="Corrected",
            posted_on="2026-03-02", splits=(SplitInput(BANK, "-12.00"), SplitInput(INCOME, "12.00")),
            reason=REASON, expected_generation=self._generation(), actor="synthetic-owner", approved=True)
        (entry,) = self._audit()
        self.assertEqual([link["provider_id"] for link in entry["linked_bank_lines"]], ["p1"])

    def test_unlinked_change_records_an_empty_bank_line_list(self):
        self._delete(transaction_id=OTHER_TXN)
        self.assertEqual(self._audit()[0]["linked_bank_lines"], [])


class ReconcileAfterChangeTests(_SetupMixin):
    """A bank line whose posting was changed or removed is a change on the reconciliation review, not a refusal."""

    def _reconcile_controlled(self, statement_date, beginning, ending, confirmed=True):
        preview = bank_review.reconciliation_preview(self.store, statement_date=statement_date, beginning=beginning,
                                                     ending=ending)
        return bank_review.reconcile_account(self.store, statement_date, beginning, ending,
                                             confirmed=preview if confirmed else None)

    def test_controlled_unreconciled_posting_deleted_is_listed_and_does_not_refuse(self):
        preview = bank_review.reconciliation_preview(self.store, statement_date="2026-12-31", beginning="0.00",
                                                     ending="-10.00")
        self.assertEqual(preview.balance.adjusted, D("0.00"))
        self._delete()
        preview = bank_review.reconciliation_preview(self.store, statement_date="2026-12-31", beginning="0.00",
                                                     ending="-10.00")
        self.assertEqual([c.transaction_id for c in preview.balance.changes], [self.native_id])
        self.assertEqual(preview.balance.changes[0].bank_lines, ("p1",))
        self.assertEqual(preview.balance.adjusted, D("0.00"))
        self.assertTrue(preview.balanced)
        saved = bank_review.reconcile_account(self.store, "2026-12-31", "0.00", "-10.00", confirmed=preview)
        self.assertEqual(saved.changes[0]["bank_lines"], ["p1"])
        self.assertEqual(saved.adjusted_beginning, D("0.00"))

    def test_a_line_with_no_posting_and_no_recorded_change_is_still_refused(self):
        from aera.company_records import update_group
        update_group(self.store, "postings", list, lambda _old: ([], None))
        with self.assertRaises(bank_review.BankReviewError) as ctx:
            bank_review.reconcile_native(self.store, self.service, statement_date="2026-03-31", beginning="0.00",
                                         ending="-10.00", actor="synthetic-test", audit_entries=[],
                                         confirmed=bank_review.reconciliation_preview(
                                             self.store, statement_date="2026-03-31", beginning="0.00",
                                             ending="-10.00", audit_entries=[]))
        self.assertIn("not linked to a native transaction", str(ctx.exception))

    def test_review_says_changes_do_not_move_an_unreconciled_beginning(self):
        self._delete()
        preview = bank_review.reconciliation_preview(self.store, statement_date="2026-12-31", beginning="0.00",
                                                     ending="-10.00")
        text = "\n".join(bank_review.review_text(preview))
        self.assertIn("They do not change the beginning balance.", text)
        self.assertIn("reason: " + REASON, text)
        self.assertIn("by synthetic-owner", text)
        self.assertIn("bank lines p1", text)
        self.assertIn("Adjusted beginning balance: 0.00.", text)


class ReconciledChangeTests(_SetupMixin):
    def test_a_change_to_a_reconciled_posting_moves_the_beginning_and_the_review_says_why(self):
        # The controlled double sets GnuCash's reconcile flag, so the posting is a reconciled one.
        bank_review.reconcile_native(self.store, self.service, statement_date="2026-12-31", beginning="0.00",
                                     ending="-10.00", actor="synthetic-test",
                                     confirmed=bank_review.reconciliation_preview(
                                         self.store, statement_date="2026-12-31", beginning="0.00",
                                         ending="-10.00"))
        self.service.delete_transaction(
            self.path, command_id=str(uuid4()), transaction_id=self.native_id, reason=REASON,
            expected_generation=self._generation(), actor="synthetic-owner", approved=True,
            override_reconciled=True)
        preview = bank_review.reconciliation_preview(self.store, statement_date="2026-12-31", beginning="-10.00",
                                                     ending="0.00")
        self.assertEqual(preview.balance.adjustment, D("10.00"))
        self.assertEqual(preview.balance.adjusted, D("0.00"))
        self.assertTrue(preview.balanced)
        text = "\n".join(bank_review.review_text(preview))
        self.assertIn("The beginning balance differs from the last reconciliation because of changes made by the "
                      "user, listed below.", text)
        self.assertIn("(reconciled split)", text)

if __name__ == "__main__":
    unittest.main()
