"""Warning and explicit confirmation before a register edit or delete of a posting that a saved bank line points to;
the banking reconcile review shows the changes and says why the beginning balance differs. Offscreen Qt. The register
uses the labelled controlled double from test_register_changes (not GnuCash). Synthetic data only."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from PySide6.QtWidgets import QApplication, QDialog, QInputDialog, QMessageBox

from aera import bank_review
from aera.audit_log import GENESIS_HASH, make_entry
from aera.company import CompanyService
from aera.company_records import load_state
from aera.feeds import Consent, Credential, FeedTransaction
from aera.models import PostingCommand, SplitInput
from aera.postings import post_and_record, read_postings
from aera.storage import CompanyStore
from aera.ui.banking import BankingPage
from aera.ui.demo import DemoEngine
from aera.ui.register import PostingChangeDialog, RegisterPage
from aera.ui.shell import MainWindow
from test_register_changes import RegisterLedgerDouble

APP = QApplication.instance() or QApplication([])
BANK = DemoEngine.BANK
INCOME = DemoEngine.INCOME
CONSENT = Consent(provider="synthetic-provider", granted_by="owner", scope="read-transactions")
CRED = Credential("synthetic-provider", "SYNTHETIC-SECRET")


class FakeAdapter:
    def __init__(self, transactions):
        self.transactions = list(transactions)

    def fetch(self, credential, since):
        return list(self.transactions)


class RegisterWarningTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "register-warning.aera"
        self.engine = RegisterLedgerDouble()
        service = CompanyService(self.engine)
        service.create(self.path, name="Synthetic Warning")
        self.store = CompanyStore(self.path)
        company_id = self.store.read().metadata["company_id"]
        self.command_id = str(uuid4())
        post_and_record(service, self.path, PostingCommand(
            self.command_id, company_id, "2026-03-02", "USD", "Synthetic receipt",
            (SplitInput(BANK, "10.00"), SplitInput(INCOME, "-10.00"))), actor="synthetic-test")
        bank_review.sync_into_company(self.store, adapter=FakeAdapter([
            FeedTransaction("ui-1", "2026-03-02", D("10.00"), "Synthetic receipt")]),
            credential=CRED, consent=CONSENT, since="2026-01-01", bank_account_id=BANK)
        bank_review.match(self.store, "ui-1", self.command_id)
        self.win = MainWindow(Path(self.folder.name), engine=self.engine)
        self.addCleanup(self.win.close)
        self.win.open_company_path(self.path)
        self.win.open_page("transactions")
        self.page = self.win.tabs.currentWidget()
        self.assertIsInstance(self.page, RegisterPage)
        self.page.select_account(BANK)
        self.page.refresh()
        self.page.table.setCurrentCell(0, 0)
        self.page.table.selectRow(0)

    def _recorded(self):
        return self.page.table.rowCount()

    def test_delete_dialog_names_the_bank_line_and_refuses_until_confirmed(self):
        seen = {}

        def run(dialog):
            seen["text"] = dialog.warning.text() if dialog.warning is not None else ""
            seen["confirm"] = dialog.confirm.isChecked() if dialog.confirm is not None else None
            dialog.reason.setText("Synthetic duplicate")
            dialog._accept()
            seen["accepted_without_confirm"] = dialog.result() == QDialog.Accepted
            dialog.confirm.setChecked(True)
            dialog._accept()
            return dialog.result()

        with patch.object(PostingChangeDialog, "exec", new=run):
            self.page._on_delete()
        self.assertIn("ui-1", seen["text"])
        self.assertIn("2026-03-02", seen["text"])
        self.assertIn("10.00", seen["text"])
        self.assertFalse(seen["accepted_without_confirm"])
        self.assertEqual(seen["confirm"], False)
        self.assertEqual(self._recorded(), 0)
        (entry,) = load_state(self.store)["audit"]
        self.assertEqual(entry["linked_bank_lines"], [{"provider_id": "ui-1", "command_id": self.command_id}])

    def test_edit_dialog_shows_the_same_warning_and_needs_confirmation(self):
        seen = {}

        def run(dialog):
            seen["text"] = dialog.warning.text() if dialog.warning is not None else ""
            dialog.description.setText("Corrected receipt")
            dialog.reason.setText("Synthetic correction")
            dialog._accept()
            seen["accepted_without_confirm"] = dialog.result() == QDialog.Accepted
            dialog.confirm.setChecked(True)
            dialog._accept()
            return dialog.result()

        with patch.object(PostingChangeDialog, "exec", new=run):
            self.page._on_edit()
        self.assertIn("ui-1", seen["text"])
        self.assertFalse(seen["accepted_without_confirm"])
        self.assertEqual(self.page.table.item(0, 2).text(), "Corrected receipt")

    def test_dialog_without_bank_lines_has_no_confirmation_box(self):
        dialog = PostingChangeDialog("Delete posted entry", summary="Delete?", warning_lines=())
        self.assertIsNone(dialog.confirm)
        self.assertIsNone(dialog.warning)
        dialog.close()

    def test_cancelling_the_warning_changes_nothing(self):
        before = self.store.read().generation
        with patch.object(PostingChangeDialog, "exec", return_value=0):
            self.page._on_delete()
        self.assertEqual(self.store.read().generation, before)
        self.assertEqual(self._recorded(), 1)


class BankingReviewTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def test_review_lists_the_user_change_and_says_the_beginning_balance_differs_because_of_it(self):
        self.win.load_demo_company()
        workspace = self.win.workspace
        bank_review.sync_into_company(CompanyStore(workspace.path), adapter=FakeAdapter([
            FeedTransaction("p1", "2026-03-02", D("-10.00"), "Synthetic")]),
            credential=CRED, consent=CONSENT, since="2026-01-01", bank_account_id=BANK)
        self.win.open_page("banking")
        page = self.win.tabs.currentWidget()
        self.assertIsInstance(page, BankingPage)
        page.do_categorise("p1", INCOME)
        page.do_post("p1")
        fields = {"actor": "synthetic-owner", "command_id": str(uuid4()), "action": "delete",
                  "transaction_id": "d" * 32,
                  "before": {"posted_on": "2026-03-02", "description": "Synthetic", "splits": [
                      {"account_id": BANK, "value": "10.00", "memo": ""},
                      {"account_id": INCOME, "value": "-10.00", "memo": ""}]},
                  "after": {}, "reason": "Synthetic duplicate", "reconciled_touched": True,
                  "linked_documents_broken": [], "linked_bank_lines": [{"provider_id": "p1",
                                                                       "command_id": str(uuid4())}]}
        entry = make_entry(fields, sequence=1, previous_hash=GENESIS_HASH, timestamp="2026-03-01T10:00:00+00:00")
        captured = {}

        def capture(box):
            captured["text"] = box.informativeText()
            return QMessageBox.Save

        answers = [("100.00", True), ("80.00", True), ("2026-03-31", True)]
        with patch.object(QInputDialog, "getText", side_effect=answers), \
                patch.object(bank_review, "saved_audit_entries", return_value=[entry]), \
                patch.object(QMessageBox, "exec", new=lambda box: capture(box)):
            page._on_reconcile()
        text = captured["text"]
        self.assertIn("The beginning balance differs from the last reconciliation because of changes made by the "
                      "user, listed below.", text)
        self.assertIn("#1 delete d" + "d" * 31, text)
        self.assertIn("reason: Synthetic duplicate", text)
        self.assertIn("by synthetic-owner", text)
        self.assertIn("bank lines p1", text)
        self.assertIn("Changes to reconciled splits: -10.00.", text)
        self.assertIn("Adjusted beginning balance: 90.00.", text)
        self.assertIn("[DEMO] Reconciliation recorded", page.notice.text())


if __name__ == "__main__":
    unittest.main()
