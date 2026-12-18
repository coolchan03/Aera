"""Fresh companies and older files without an audit group (synthetic data, controlled DemoEngine).

A new company saves an empty audit group, so reconciling it with no edits succeeds and says there are no changes.
An older file with no audit group is treated as "no changes" only when its event history shows no edit or delete;
otherwise the reconciliation is refused with a message."""
from contextlib import closing
import json
import sqlite3
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera import bank_review
from aera.bank_review import BankReviewError
from aera.company import CompanyService
from aera.company_records import load_state
from aera.feeds import Consent, Credential
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine

BANK = DemoEngine.BANK
CONSENT = Consent(provider="synthetic-provider", granted_by="owner", scope="read-transactions")
CRED = Credential("synthetic-provider", "SYNTHETIC-SECRET")


class EmptyFeed:
    def fetch(self, credential, since):
        return []


def make_history_unverifiable(store, path):
    """An older file: no audit group, and an edit event in its history. Its changes cannot be shown."""
    import json
    import sqlite3
    raw = json.loads(store.load_records())
    del raw["audit"]
    store.save_records(json.dumps(raw, sort_keys=True, separators=(",", ":")))
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("INSERT INTO audit_events(action,actor,occurred_at,generation,before_hash,after_hash,"
                           "details) VALUES(?,?,?,?,?,?,?)",
                           ("transaction.edited", "synthetic", "2026-03-01T00:00:00+00:00", 1, None, "0" * 64, "{}"))


class FreshCompanyTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "fresh.aera"
        CompanyService(DemoEngine()).create(self.path, name="Synthetic Fresh")
        self.store = CompanyStore(self.path)
        bank_review.sync_into_company(self.store, adapter=EmptyFeed(), credential=CRED, consent=CONSENT,
                                      since="2026-01-01", bank_account_id=BANK)

    def test_new_company_saves_an_empty_audit_group(self):
        self.assertEqual(load_state(self.store).get("audit"), [])

    def test_fresh_company_reconciles_with_no_changes_and_says_so(self):
        preview = bank_review.reconciliation_preview(self.store, statement_date="2026-03-31",
                                                     beginning="0.00", ending="0.00")
        self.assertTrue(preview.balance.no_changes)
        self.assertTrue(preview.balanced)
        self.assertIn("No changes since the last reconciliation.", bank_review.review_text(preview))
        bank_review.reconcile_account(self.store, "2026-03-31", "0.00", "0.00",
                                      confirmed=bank_review.reconciliation_preview(
                                          self.store, statement_date="2026-03-31", beginning="0.00", ending="0.00"))
        saved = load_state(self.store)["reconciliation"].latest(BANK)
        self.assertEqual(saved.statement_date, "2026-03-31")
        self.assertEqual(saved.changes, ())


class OlderFileWithoutAuditGroupTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "older.aera"
        CompanyService(DemoEngine()).create(self.path, name="Synthetic Older")
        self.store = CompanyStore(self.path)
        bank_review.sync_into_company(self.store, adapter=EmptyFeed(), credential=CRED, consent=CONSENT,
                                      since="2026-01-01", bank_account_id=BANK)
        # An older file: the records document has no audit group at all.
        raw = json.loads(self.store.load_records())
        del raw["audit"]
        self.store.save_records(json.dumps(raw, sort_keys=True, separators=(",", ":")))

    def _add_legacy_event(self, action):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("INSERT INTO audit_events(action,actor,occurred_at,generation,before_hash,after_hash,"
                               "details) VALUES(?,?,?,?,?,?,?)",
                               (action, "synthetic", "2026-03-01T00:00:00+00:00", 1, None, "0" * 64, "{}"))

    def test_without_audit_group_and_without_edit_history_it_is_no_changes(self):
        preview = bank_review.reconciliation_preview(self.store, statement_date="2026-03-31",
                                                     beginning="0.00", ending="0.00")
        self.assertTrue(preview.balance.no_changes)
        self.assertIn("No changes since the last reconciliation.", bank_review.review_text(preview))

    def test_without_audit_group_but_with_an_edit_event_is_refused_with_a_message(self):
        self._add_legacy_event("transaction.edited")
        with self.assertRaises(BankReviewError) as ctx:
            bank_review.reconciliation_preview(self.store, statement_date="2026-03-31", beginning="0.00",
                                               ending="0.00")
        self.assertIn("Change history is not available", str(ctx.exception))
        self.assertNotIn("reconciliation", load_state(self.store))

    def test_without_audit_group_but_with_a_delete_event_is_refused_with_a_message(self):
        self._add_legacy_event("transaction.deleted")
        with self.assertRaises(BankReviewError) as ctx:
            bank_review.reconciliation_preview(self.store, statement_date="2026-03-31", beginning="0.00",
                                               ending="0.00")
        self.assertIn("Change history is not available", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
