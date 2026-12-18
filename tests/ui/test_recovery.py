import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from unittest import mock
from uuid import uuid4

from PySide6.QtWidgets import QApplication

from aera.models import PostingCommand, SplitInput
from aera.postings import post_and_record, read_postings
from aera.storage import CompanyStore
from aera.ui import entry_service, recovery, services
from aera.ui.journal import JournalPage, open_journal
from aera.ui.register import RegisterPage
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])
BANK = "a" * 32
INCOME = "b" * 32


def ask_with(choice):
    calls = []

    def ask(window, kinds):
        calls.append(list(kinds))
        return choice
    ask.calls = calls
    return ask


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.folder.cleanup)
        self.config = Path(self.folder.name) / "config"

    def window(self, ask):
        win = MainWindow(self.config)
        win.recovery_ask = ask
        self.addCleanup(win.close)
        return win

    def demo_path(self):
        return services.load_demo(self.config).path

    def register_of(self, win):
        win.open_page("transactions")
        page = win.tabs.currentWidget()
        self.assertIsInstance(page, RegisterPage)
        return page

    def crash_with_unsaved_register_edit(self):
        """Simulate a crash: an unsaved entry is typed, the autosave is written, and the window is dropped
        without posting or discarding anything."""
        first = self.window(ask_with("discard"))
        first.load_demo_company()
        page = self.register_of(first)
        page.entry_date.setText("2026-03-12")
        page.entry_description.setText("UNSAVED DEMO entry before crash")
        page.entry_transfer.setCurrentIndex(page.entry_transfer.findData(INCOME))
        page.entry_deposit.setText("33.00")
        path = first.workspace.path
        first.close()
        return path

    def test_crash_writes_autosave_beside_company_file(self):
        path = self.crash_with_unsaved_register_edit()
        autosave = recovery.autosave_path(path)
        self.assertTrue(autosave.exists())
        self.assertEqual(autosave.name, path.name + ".autosave")
        self.assertEqual(autosave.parent, path.parent)

    def test_reopen_offers_restore_and_restore_loads_the_entry(self):
        path = self.crash_with_unsaved_register_edit()
        ask = ask_with("restore")
        win = self.window(ask)
        win.load_demo_company()
        self.assertEqual(ask.calls, [["register"]])
        page = win.tabs.currentWidget()
        self.assertIsInstance(page, RegisterPage)
        self.assertEqual(page.entry_description.text(), "UNSAVED DEMO entry before crash")
        self.assertEqual(page.entry_deposit.text(), "33.00")
        self.assertEqual(page.entry_date.text(), "2026-03-12")
        self.assertTrue(recovery.autosave_path(path).exists(),
                        "restore keeps the autosave until the entry is saved")

    def test_discard_removes_autosave_and_leaves_the_company_untouched(self):
        path = self.crash_with_unsaved_register_edit()
        company_bytes = path.read_bytes()
        ask = ask_with("discard")
        win = self.window(ask)
        win.load_demo_company()
        self.assertEqual(ask.calls, [["register"]])
        self.assertFalse(recovery.autosave_path(path).exists())
        self.assertEqual(path.read_bytes(), company_bytes)
        self.assertFalse(any("UNSAVED" in p["description"] for p in read_postings(CompanyStore(path))))

    def test_no_autosave_means_no_offer(self):
        ask = ask_with("restore")
        win = self.window(ask)
        win.load_demo_company()
        self.assertEqual(ask.calls, [])

    def test_saving_the_restored_entry_deletes_the_autosave(self):
        path = self.crash_with_unsaved_register_edit()
        win = self.window(ask_with("restore"))
        win.load_demo_company()
        page = win.tabs.currentWidget()
        page._post_row()
        self.assertEqual(page.row_error.text(), "Saved.")
        self.assertFalse(recovery.autosave_path(path).exists())
        self.assertTrue(any("UNSAVED DEMO entry" in p["description"] for p in read_postings(CompanyStore(path))))

    def test_conflict_is_reported_and_neither_file_is_overwritten(self):
        path = self.crash_with_unsaved_register_edit()
        # The saved company file changes after the autosave was written (for example, another session posts).
        ws = services.load_demo(self.config)
        meta = CompanyStore(path).read().metadata
        command = PostingCommand(str(uuid4()), meta["company_id"], "2026-03-02", "USD", "other session",
                                 (SplitInput(BANK, "1.00"), SplitInput(INCOME, "-1.00")))
        post_and_record(ws.service, path, command, actor="other-session")
        autosave_bytes = recovery.autosave_path(path).read_bytes()
        company_bytes = path.read_bytes()

        ask = ask_with("restore")
        win = self.window(ask)
        win.load_demo_company()
        self.assertEqual(ask.calls, [], "no restore offer when the company file changed")
        self.assertIn("changed after this autosave was written", win.statusBar().currentMessage())
        self.assertEqual(recovery.autosave_path(path).read_bytes(), autosave_bytes)
        self.assertEqual(path.read_bytes(), company_bytes)
        with self.assertRaises(recovery.AutosaveConflict):
            recovery.save_draft(path, "register", {"description": "would overwrite"})
        self.assertEqual(recovery.autosave_path(path).read_bytes(), autosave_bytes)

    def test_unreadable_autosave_is_reported_and_kept(self):
        path = self.demo_path()
        recovery.autosave_path(path).write_text("{not json", encoding="utf-8")
        ask = ask_with("discard")
        win = self.window(ask)
        win.load_demo_company()
        self.assertEqual(ask.calls, [])
        self.assertEqual(recovery.autosave_path(path).read_text(encoding="utf-8"), "{not json")

    def test_clearing_the_entry_row_removes_its_draft(self):
        path = self.crash_with_unsaved_register_edit()
        win = self.window(ask_with("discard"))
        win.load_demo_company()
        page = self.register_of(win)
        page.load_draft({"description": "x", "deposit": "1.00", "date": "2026-03-12"})
        self.assertTrue(recovery.autosave_path(path).exists())
        page.entry_description.clear()
        page.entry_deposit.clear()
        self.assertFalse(recovery.autosave_path(path).exists())

    def test_register_post_keeps_unsaved_journal_draft_and_retires_only_its_own(self):
        path = self.demo_path()
        win = self.window(ask_with("discard"))
        win.load_demo_company()
        register = self.register_of(win)
        register.entry_description.setText("register draft")
        register.entry_deposit.setText("2.00")
        journal = open_journal(win)
        self.assertIsInstance(journal, JournalPage)
        journal.load_draft({"date": "2026-03-20", "description": "journal draft",
                            "lines": [[BANK, "5.00", "", ""], [INCOME, "", "5.00", ""]]})
        self.assertEqual(set(recovery.pending(path).drafts), {"register", "journal"})
        # Post the register draft: its draft is removed, the journal draft is kept and re-tied.
        register._post_row()
        self.assertEqual(register.row_error.text(), "Saved.")
        self.assertEqual(set(recovery.pending(path).drafts), {"journal"})
        journal.post()
        self.assertEqual(journal.message.text(), "Saved.")
        self.assertEqual(recovery.pending(path).status, "none")
        self.assertFalse(recovery.autosave_path(path).exists())

    def test_void_keeps_unsaved_journal_draft(self):
        path = self.demo_path()
        win = self.window(ask_with("discard"))
        win.load_demo_company()
        journal = open_journal(win)
        journal.load_draft({"date": "2026-03-20", "description": "still here",
                            "lines": [[BANK, "1.00", "", ""], [INCOME, "", "1.00", ""]]})
        target = entry_service.saved_postings(win.workspace)[0]["command_id"]
        row = next(r for r in range(journal.saved.rowCount()) if journal.saved.item(r, 3).text() == target)
        journal.saved.setCurrentCell(row, 0)
        journal.reversal_date.setText("2026-03-21")
        with mock.patch("aera.ui.journal.QInputDialog.getText", return_value=("void for test", True)):
            journal.void_selected()
        self.assertIn("Voided", journal.message.text())
        self.assertEqual(recovery.pending(path).drafts["journal"]["description"], "still here")


if __name__ == "__main__":
    unittest.main()
