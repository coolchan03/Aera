import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QTableWidget

from aera import bank_review, security
from aera.bank_review import read_book
from aera.company import CompanyService
from aera.company_records import load_state
from aera.feeds import Consent, Credential, FeedTransaction
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.banking import BankingPage, EditLineDialog
from aera.ui.demo import DemoEngine
from aera.ui.shell import MainWindow
from tests.test_fresh_company_reconciliation import make_history_unverifiable

APP = QApplication.instance() or QApplication([])
BANK = DemoEngine.BANK
INCOME = DemoEngine.INCOME
CONSENT = Consent(provider="synthetic-provider", granted_by="owner", scope="read-transactions")
CRED = Credential("synthetic-provider", "SYNTHETIC-SECRET")


class FakeAdapter:
    def __init__(self, transactions):
        self.transactions = transactions

    def fetch(self, credential, since):
        return list(self.transactions)


def _texts(widget):
    return "\n".join(label.text() for label in widget.findChildren(QLabel))


def _task_values(page):
    table = page.tasks
    return {table.item(r, 0).text(): table.item(r, 1).text() for r in range(table.rowCount())}


class BankingPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def _sync(self, workspace, transactions):
        return bank_review.sync_into_company(CompanyStore(workspace.path), adapter=FakeAdapter(transactions),
                                             credential=CRED, consent=CONSENT, since="2026-01-01",
                                             bank_account_id=BANK)

    def _demo_with_feed(self, transactions):
        self.win.load_demo_company()
        workspace = self.win.workspace
        self._sync(workspace, transactions)
        self.win.open_page("banking")
        return workspace, self.win.tabs.currentWidget()

    def test_card_is_not_available_until_a_feed_is_synced_then_counts_lines(self):
        self.win.load_demo_company()
        self.win.open_page("dashboard")
        dashboard = self.win.tabs.currentWidget()
        self.assertEqual(_task_values(dashboard)["Unmatched bank lines"], "not available")
        self._sync(self.win.workspace, [FeedTransaction("p1", "2026-03-02", D("-4.00"), "Synthetic")])
        self.win.pages["dashboard"].refresh()
        self.assertEqual(_task_values(dashboard)["Unmatched bank lines"], "1")

    def test_synced_zero_lines_show_zero_not_not_available(self):
        self.win.load_demo_company()
        self._sync(self.win.workspace, [])
        self.win.open_page("dashboard")
        self.assertEqual(_task_values(self.win.tabs.currentWidget())["Unmatched bank lines"], "0")

    def test_page_lists_lines_with_status(self):
        workspace, page = self._demo_with_feed([FeedTransaction("p1", "2026-03-02", D("-4.00"), "Synthetic a"),
                                                FeedTransaction("p2", "2026-03-03", D("9.00"), "Synthetic b")])
        table = page.findChildren(QTableWidget)[0]
        self.assertEqual(table.rowCount(), 2)
        self.assertEqual(table.item(0, 3).text(), "unmatched")
        self.assertIn("Unmatched: 2", _texts(page))

    def test_edit_line_button_changes_a_review_line_without_posting(self):
        workspace, page = self._demo_with_feed([FeedTransaction("p1", "2026-03-02", D("-4.00"), "Synthetic old")])
        self.assertIn("Edit line...", page.buttons)
        self.assertTrue(page.buttons["Edit line..."].isEnabled())
        before_postings = services.read_postings_for(workspace)
        page.table.selectRow(0)
        saved = page.do_edit_line("p1", date="2026-03-06", amount="-12.50", description="Corrected payee")
        self.assertEqual((saved["date"], saved["amount"], saved["description"]),
                         ("2026-03-06", "-12.50", "Corrected payee"))
        self.assertEqual((page.table.item(0, 0).text(), page.table.item(0, 1).text(), page.table.item(0, 2).text(),
                          page.table.item(0, 3).text()), ("2026-03-06", "Corrected payee", "-12.50", "unmatched"))
        self.assertIn("Nothing was posted", page.notice.text())
        line = read_book(CompanyStore(workspace.path)).line("p1")
        self.assertEqual((line.date, line.amount, line.description), ("2026-03-06", D("-12.50"), "Corrected payee"))
        self.assertEqual(line.fingerprint, line.transaction().fingerprint)
        self.assertEqual(services.read_postings_for(workspace), before_postings)

    def test_edit_line_dialog_uses_typed_values_and_refuses_posted_lines(self):
        workspace, page = self._demo_with_feed([FeedTransaction("p1", "2026-03-02", D("-4.00"), "Synthetic old"),
                                                FeedTransaction("p2", "2026-03-03", D("9.00"), "Synthetic other")])
        dialog = EditLineDialog(read_book(CompanyStore(workspace.path)).line("p1"))
        self.addCleanup(dialog.close)
        self.assertEqual(dialog.values(), {"date": "2026-03-02", "description": "Synthetic old", "amount": "-4.00"})

        def fill_and_accept(view):
            view.date.setText("2026-03-07")
            view.description.setText("Edited in dialog")
            view.amount.setText("-8.25")
            return QDialog.Accepted

        page.table.selectRow(0)
        with patch.object(EditLineDialog, "exec", fill_and_accept):
            page._on_edit_line()
        self.assertIsNotNone(page.last_edit_dialog)
        row = next(r for r in range(page.table.rowCount()) if page.table.item(r, 0).data(Qt.UserRole) == "p1")
        self.assertEqual((page.table.item(row, 0).text(), page.table.item(row, 1).text(), page.table.item(row, 2).text()),
                         ("2026-03-07", "Edited in dialog", "-8.25"))
        self.assertEqual(page.table.currentRow(), row)

        page.do_categorise("p1", INCOME)
        page.do_post("p1")
        page.do_edit_line("p2", date="not-a-date")
        self.assertIn("Nothing was changed", page.notice.text())
        page.do_edit_line("p1", date="2026-03-09", amount="-1.00", description="Too late")
        self.assertIn("already posted", page.notice.text())
        self.assertIn("Nothing was changed", page.notice.text())
        saved = read_book(CompanyStore(workspace.path)).line("p1")
        self.assertEqual((saved.date, saved.amount, saved.description), ("2026-03-07", D("-8.25"), "Edited in dialog"))

    def test_edit_line_requires_records_permission_and_shows_refusal(self):
        workspace, page = self._demo_with_feed([FeedTransaction("p1", "2026-03-02", D("-4.00"), "Synthetic old")])
        before = read_book(CompanyStore(workspace.path)).digest()
        page.table.selectRow(0)
        with patch.object(services, "require", side_effect=security.AccessDenied("Role 'limited' may not records.")) as require:
            self.assertIsNone(page.do_edit_line("p1", amount="-5.00"))
        require.assert_called_once_with(workspace, "records")
        self.assertIn("may not records", page.notice.text())
        self.assertEqual(read_book(CompanyStore(workspace.path)).digest(), before)
        with patch.object(services, "require") as require:
            page.do_edit_line("p1", amount="-5.00")
        require.assert_called_once_with(workspace, "records")
        self.assertEqual(read_book(CompanyStore(workspace.path)).line("p1").amount, D("-5.00"))

    def test_post_without_category_is_refused_with_visible_message(self):
        workspace, page = self._demo_with_feed([FeedTransaction("p1", "2026-03-02", D("-4.00"), "Synthetic a")])
        page.table.selectRow(0)
        page._on_post()
        self.assertIn("Nothing was posted", page.notice.text())
        self.assertIn("choose an offset account", page.notice.text())

    def test_categorise_then_post_updates_status_and_ledger(self):
        workspace, page = self._demo_with_feed([FeedTransaction("p1", "2026-03-02", D("-4.00"), "Synthetic a")])
        page.do_categorise("p1", INCOME)
        self.assertEqual(page.table.item(0, 3).text(), "categorised")
        page.do_post("p1")
        self.assertEqual(page.table.rowCount(), 0)  # nothing left to review
        page.show_lines.setCurrentIndex(1)
        self.assertEqual(page.table.item(0, 3).text(), "posted")
        self.assertIn("Posted", page.notice.text())

    def test_categorise_unknown_account_is_refused(self):
        workspace, page = self._demo_with_feed([FeedTransaction("p1", "2026-03-02", D("-4.00"), "Synthetic a")])
        page.do_categorise("p1", "f" * 32)
        self.assertEqual(page.table.item(0, 3).text(), "unmatched")

    def test_post_without_engine_is_refused(self):
        path = Path(self.folder.name) / "real.aera"
        CompanyService(DemoEngine()).create(path, name="Synthetic Real")
        self.win._open(services.open_company(path, None))
        self._sync(self.win.workspace, [FeedTransaction("p1", "2026-03-02", D("-4.00"), "Synthetic a")])
        bank_review.categorise(CompanyStore(path), "p1", INCOME, {INCOME})
        self.win.open_page("banking")
        page = self.win.tabs.currentWidget()
        self.assertIsInstance(page, BankingPage)
        page.table.selectRow(0)
        page._on_post()
        self.assertIn("native GnuCash engine", page.notice.text())

    def test_warning_is_visible_at_the_top_when_a_reconciled_transaction_changed(self):
        workspace, page = self._demo_with_feed([])
        from aera.audit_log import _hash_of
        entry = {"sequence": 1, "timestamp": "2026-04-02T12:00:00+00:00", "actor": "synthetic-user",
                 "command_id": "cmd-1", "action": "delete", "transaction_id": "txn-1",
                 "before": {"posted_on": "2026-04-02", "description": "Synthetic",
                            "splits": [{"account_id": BANK, "value": "5.00", "memo": ""}]},
                 "after": {}, "reason": "Synthetic removal", "reconciled_touched": True,
                 "previous_hash": "0" * 64}
        entry["entry_hash"] = _hash_of(entry)
        entries = [entry]
        with patch.object(bank_review, "saved_audit_entries", return_value=entries):
            page.refresh()
        self.assertFalse(page.warning.isHidden())
        self.assertIn("Warning: 1 change(s) to reconciled transactions", page.warning.text())
        self.assertIs(page.layout().itemAt(0).widget(), page.warning)

    def test_no_warning_when_no_reconciled_transaction_changed(self):
        workspace, page = self._demo_with_feed([])
        with patch.object(bank_review, "saved_audit_entries", return_value=[]):
            page.refresh()
        self.assertTrue(page.warning.isHidden())

    def test_reconcile_without_change_history_is_refused_and_nothing_is_saved(self):
        workspace, page = self._demo_with_feed([])
        make_history_unverifiable(CompanyStore(workspace.path), workspace.path)
        page.do_reconcile("2026-03-31", "0.00", "0.00")
        self.assertIn("Change history is not available", page.notice.text())
        self.assertNotIn("reconciliation", load_state(CompanyStore(workspace.path)))

    def test_reconcile_notice_says_controlled_engine(self):
        workspace, page = self._demo_with_feed([])
        with patch.object(bank_review, "saved_audit_entries", return_value=[]):
            page.do_reconcile("2026-03-31", "0.00", "0.00",
                              confirmed=bank_review.reconciliation_preview(
                                  CompanyStore(workspace.path), statement_date="2026-03-31", beginning="0.00",
                                  ending="0.00", audit_entries=[]))
        self.assertIn("[DEMO]", page.notice.text())
        self.assertIn("controlled engine", page.notice.text())
        self.assertIn("No GnuCash flags were written", page.notice.text())


if __name__ == "__main__":
    unittest.main()
