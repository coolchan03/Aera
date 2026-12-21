"""Controlled-engine reconciliation shows the changes since last reconciliation, requires confirmation, and
stores the confirmed changes in the reconciliation record. Synthetic data; the demo engine stands in for the
native engine."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch

from aera.audit_log import _hash_of
from aera import bank_review
from aera.bank_review import BankReviewError
from aera.company import CompanyService
from aera.company_records import load_state
from aera.feeds import Consent, Credential, FeedTransaction
from aera.records_store import decode_records, encode_records
from aera.reconciliation import ReconciliationHistory
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine
from tests.test_fresh_company_reconciliation import make_history_unverifiable
from tests.test_reconciliation_changes import chain, entry

BANK = DemoEngine.BANK
INCOME = DemoEngine.INCOME


def side(bank, income=None):
    """Synthetic split values for the demo bank account and income account."""
    income = income if income is not None else str(-D(bank))
    return {"posted_on": "2026-04-15", "description": "Synthetic", "splits": [
        {"account_id": BANK, "value": bank, "memo": ""}, {"account_id": INCOME, "value": income, "memo": ""}]}

CONSENT = Consent(provider="synthetic-provider", granted_by="owner", scope="read-transactions")
CRED = Credential("synthetic-provider", "SYNTHETIC-SECRET")


class FakeAdapter:
    def __init__(self, transactions):
        self.transactions = list(transactions)

    def fetch(self, credential, since):
        return list(self.transactions)


def tx(pid, amount, date):
    return FeedTransaction(pid, date, D(amount), "Synthetic payee")


class ConfirmedReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        self.service = CompanyService(DemoEngine())
        self.service.create(self.path, name="Synthetic Confirm")
        self.store = CompanyStore(self.path)
        bank_review.sync_into_company(
            self.store, adapter=FakeAdapter([tx("p1", "-10.00", "2026-03-02"), tx("p2", "25.00", "2026-04-03")]),
            credential=CRED, consent=CONSENT, since="2026-01-01", bank_account_id=BANK)
        bank_review.categorise(self.store, "p1", INCOME, {INCOME})
        bank_review.post_line(self.store, self.service, "p1", actor="test")
        # Opening reconciliation (no prior record): 100.00 with -10.00 cleared ties to 90.00.
        # Saved on the statement date (UTC) so later synthetic changes on 2026-04-15 fall after it.
        with patch.object(bank_review, "_utc_now", return_value="2026-03-31T18:00:00+00:00"):
            bank_review.reconcile_account(self.store, "2026-03-31", "100.00", "90.00", audit_entries=[],
                                          confirmed=self._preview("2026-03-31", "100.00", "90.00", []))

    def _preview(self, date, begin, end, entries):
        return bank_review.reconciliation_preview(self.store, statement_date=date, beginning=begin,
                                                 ending=end, audit_entries=entries)

    def _reconcile(self, date, begin, end, entries, confirmed):
        return bank_review.reconcile_account(self.store, date, begin, end, audit_entries=entries,
                                             confirmed=confirmed)

    def test_preview_with_no_changes_says_so_and_keeps_the_previous_ending(self):
        preview = self._preview("2026-04-30", "90.00", "90.00", [])
        self.assertTrue(preview.balance.no_changes)
        self.assertEqual(preview.balance.adjusted, D("90.00"))
        self.assertTrue(preview.balanced)

    def test_reconciled_change_moves_adjusted_beginning_and_is_stored_with_the_record(self):
        # Reconciled -10.00 payment (sequence 1) is edited to -12.50 after the 2026-03-31 reconciliation.
        entries = chain(entry("2026-04-15", "edit", side("-10.00", "10.00"), side("-12.50", "12.50"),
                              touched=True, transaction="txn-p1", reason="Synthetic amount correction"))
        preview = self._preview("2026-04-30", "90.00", "87.50", entries)
        self.assertFalse(preview.balance.no_changes)
        self.assertEqual(preview.balance.adjusted, D("87.50"))
        self.assertTrue(preview.balanced)
        self.assertEqual(preview.cleared_ids, ())

    def test_saving_without_confirmation_is_refused_and_nothing_is_written(self):
        before = load_state(self.store)["reconciliation"].to_json()
        with self.assertRaises(BankReviewError) as ctx:
            self._reconcile("2026-04-30", "90.00", "90.00", [], confirmed=None)
        self.assertIn("confirm", str(ctx.exception).lower())
        self.assertEqual(load_state(self.store)["reconciliation"].to_json(), before)

    def test_stale_confirmation_is_refused(self):
        preview = self._preview("2026-04-30", "90.00", "90.00", [])
        changed = chain(entry("2026-04-15", "delete", side("10.00", "-10.00"), None, touched=True))
        with self.assertRaises(BankReviewError) as ctx:
            self._reconcile("2026-04-30", "90.00", "90.00", changed, confirmed=preview)
        self.assertIn("Review them again", str(ctx.exception))

    def test_confirmed_changes_are_saved_in_the_record_and_survive_a_reload(self):
        entries = chain(entry("2026-04-15", "edit", side("-10.00", "10.00"), side("-12.50", "12.50"),
                              touched=True, transaction="txn-p1", reason="Synthetic amount correction"))
        preview = self._preview("2026-04-30", "90.00", "87.50", entries)
        self.assertTrue(preview.balanced, preview.difference)
        self._reconcile("2026-04-30", "90.00", "87.50", entries, confirmed=preview)
        record = load_state(self.store)["reconciliation"].latest(BANK)
        self.assertEqual(record.adjusted_beginning, D("87.50"))
        (saved,) = record.changes
        self.assertEqual(saved["sequence"], 1)
        self.assertEqual(saved["effect"], "2.50")
        self.assertEqual(saved["reason"], "Synthetic amount correction")
        self.assertEqual(saved["actor"], "synthetic-user")
        self.assertEqual(record.difference, D("0"))
        self.assertTrue(saved["reconciled_touched"])
        reloaded = decode_records(encode_records({"reconciliation": load_state(self.store)["reconciliation"]}))
        self.assertEqual(reloaded["reconciliation"].latest(BANK).changes, record.changes)

    def test_refused_when_beginning_is_not_the_previous_reconciled_ending(self):
        with self.assertRaises(BankReviewError) as ctx:
            self._preview("2026-04-30", "95.00", "115.00", [])
        self.assertIn("previous reconciled ending", str(ctx.exception))

    def test_refused_when_history_is_missing_and_nothing_is_saved(self):
        make_history_unverifiable(self.store, self.path)
        with self.assertRaises(BankReviewError) as ctx:
            self._preview_with_entries(None)
        self.assertIn("not available", str(ctx.exception))

    def test_refused_when_chain_is_broken(self):
        entries = chain(entry("2026-04-15", "delete", side("10.00", "-10.00"), None, touched=True))
        entries[0]["previous_hash"] = None
        with self.assertRaises(BankReviewError) as ctx:
            self._preview_with_entries(entries)
        self.assertIn("cannot be verified", str(ctx.exception))

    def _preview_with_entries(self, entries):
        return bank_review.reconciliation_preview(self.store, statement_date="2026-04-30", beginning="90.00",
                                                  ending="115.00", audit_entries=entries)

    def test_difference_after_adjustment_still_refuses_to_save(self):
        entries = chain(entry("2026-04-15", "edit", side("-10.00", "10.00"), side("-12.50", "12.50"),
                              touched=True))
        preview = self._preview("2026-04-30", "90.00", "100.00", entries)
        self.assertFalse(preview.balanced)
        with self.assertRaises(BankReviewError) as ctx:
            self._reconcile("2026-04-30", "90.00", "100.00", entries, confirmed=preview)
        self.assertIn("does not tie", str(ctx.exception))


class HistoryRecordTests(unittest.TestCase):
    def test_record_without_changes_keeps_the_old_serialised_shape(self):
        history = ReconciliationHistory()
        history.record(BANK, "2026-03-31", "90.00", "0", ("p1",))
        self.assertNotIn("changes", history.to_dict()["records"][0])
        self.assertEqual(ReconciliationHistory.from_dict(history.to_dict()).latest(BANK).changes, ())


if __name__ == "__main__":
    unittest.main()


class ReviewTextAndWatchTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        CompanyService(DemoEngine()).create(self.path, name="Synthetic Watch")
        self.store = CompanyStore(self.path)
        bank_review.sync_into_company(self.store, adapter=FakeAdapter([tx("p1", "-10.00", "2026-03-02")]),
                                      credential=CRED, consent=CONSENT, since="2026-01-01", bank_account_id=BANK)

    def test_review_text_states_no_changes_explicitly(self):
        preview = bank_review.reconciliation_preview(self.store, statement_date="2026-03-31", beginning="0.00",
                                                     ending="0.00", audit_entries=[])
        text = "\n".join(bank_review.review_text(preview))
        self.assertIn("No changes since the last reconciliation.", text)
        self.assertIn("Adjusted beginning balance: 0.00", text)

    def test_review_text_lists_each_change_with_reason_and_actor(self):
        entries = chain(entry("2026-04-15", "delete", side("12.50", "-12.50"), None, touched=True,
                              transaction="txn-x", reason="Synthetic duplicate removed"))
        preview = bank_review.reconciliation_preview(self.store, statement_date="2026-04-30", beginning="0.00",
                                                     ending="-12.50", audit_entries=entries)
        text = "\n".join(bank_review.review_text(preview))
        self.assertIn("#1 delete txn-x", text)
        self.assertIn("reason: Synthetic duplicate removed", text)
        self.assertIn("by synthetic-user", text)
        self.assertIn("Adjusted beginning balance: -12.50", text)

    def test_review_text_notes_an_older_reconciliation_saved_without_a_time(self):
        first = bank_review.reconciliation_preview(self.store, statement_date="2026-04-30", beginning="0.00",
                                                   ending="0.00", audit_entries=[])
        self.assertNotIn("saved without a time", "\n".join(bank_review.review_text(first)))
        state = load_state(self.store)
        history = state.get("reconciliation") or ReconciliationHistory()
        history.record(BANK, "2026-03-31", "0.00", "0", ())
        state["reconciliation"] = history
        self.store.save_records(encode_records(state))
        preview = bank_review.reconciliation_preview(self.store, statement_date="2026-04-30", beginning="0.00",
                                                     ending="0.00", audit_entries=[])
        self.assertIsNone(preview.last_reconciled_at)
        text = "\n".join(bank_review.review_text(preview))
        self.assertIn("saved without a time", text)
        self.assertIn("same day", text)

    def test_watch_flags_reconciled_changes_and_reports_missing_history(self):
        entries = chain(entry("2026-04-15", "delete", side("5.00", "-5.00"), None, touched=True))
        watch = bank_review.reconciliation_watch(self.store, as_of="2026-04-30", audit_entries=entries)
        self.assertEqual(len(watch.reconciled_changes), 1)
        self.assertIsNone(watch.problem)
        make_history_unverifiable(self.store, self.path)
        missing = bank_review.reconciliation_watch(self.store, as_of="2026-04-30", audit_entries=None)
        self.assertIn("not available", missing.problem)
        self.assertEqual(missing.changes, ())
