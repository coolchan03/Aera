import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from PySide6.QtWidgets import QApplication, QDialog

from aera.postings import read_postings
from aera.storage import CompanyStore
from aera.ui import entry_service, services
from aera.ui.entries import EntryError, parse_amount, register_command, register_view, split_command
from aera.ui.register import RegisterPage, SplitDialog
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])
BANK = "a" * 32
INCOME = "b" * 32
NAMES = {BANK: "Bank", INCOME: "Income", "c" * 32: "Fees"}


def posting(cid, day, splits, description="x"):
    return {"command_id": cid, "posted_on": day, "description": description,
            "splits": [[a, v] for a, v in splits]}


class RegisterRulesTests(unittest.TestCase):
    def setUp(self):
        self.postings = [
            posting("00000000-0000-0000-0000-000000000003", "2026-03-05", [(BANK, "-40.00"), (INCOME, "40.00")],
                    "refund"),
            posting("00000000-0000-0000-0000-000000000001", "2026-03-01", [(BANK, "125.25"), (INCOME, "-125.25")],
                    "receipt"),
            posting("00000000-0000-0000-0000-000000000002", "2026-03-02",
                    [(BANK, "-10.00"), (INCOME, "4.00"), ("c" * 32, "6.00")], "split buy"),
        ]

    def test_running_balance_is_chronological_regardless_of_input_order(self):
        view = register_view(self.postings, BANK, NAMES)
        self.assertEqual([r.balance for r in view.rows], [Decimal("125.25"), Decimal("115.25"), Decimal("75.25")])
        self.assertEqual([r.posted_on for r in view.rows], ["2026-03-01", "2026-03-02", "2026-03-05"])

    def test_deposit_withdrawal_and_transfer_labels(self):
        rows = register_view(self.postings, BANK, NAMES).rows
        self.assertEqual(rows[0].deposit, Decimal("125.25"))
        self.assertIsNone(rows[0].withdrawal)
        self.assertEqual(rows[0].transfer, "Income")
        self.assertEqual(rows[1].withdrawal, Decimal("10.00"))
        self.assertEqual(rows[1].transfer, "-- Split --")

    def test_date_filter_shows_balance_brought_forward(self):
        view = register_view(self.postings, BANK, NAMES, date_from="2026-03-02")
        self.assertEqual(view.brought_forward, Decimal("125.25"))
        self.assertEqual([r.balance for r in view.rows], [Decimal("115.25"), Decimal("75.25")])

    def test_text_filter_and_sort(self):
        self.assertEqual(len(register_view(self.postings, BANK, NAMES, text="REFUND").rows), 1)
        desc = register_view(self.postings, BANK, NAMES, sort="description")
        self.assertEqual([r.description for r in desc.rows], ["receipt", "refund", "split buy"])
        big = register_view(self.postings, BANK, NAMES, sort="deposit", descending=True)
        self.assertEqual(big.rows[0].description, "receipt")

    def test_bad_date_filter_and_unknown_sort_are_refused(self):
        with self.assertRaises(EntryError):
            register_view(self.postings, BANK, NAMES, date_from="03/01/2026")
        with self.assertRaises(EntryError):
            register_view(self.postings, BANK, NAMES, sort="secret")

    def test_amount_parsing_refuses_bad_text(self):
        for bad in ("", "abc", "1,00.00", "1,5", "-5", "0", "1.234"):
            with self.assertRaises(EntryError, msg=bad):
                parse_amount(bad)
        self.assertEqual(parse_amount("1000.5"), Decimal("1000.5"))
        self.assertEqual(parse_amount("1,000.00"), Decimal("1000.00"))  # thousands separators, as QuickBooks takes

    def test_one_line_entry_needs_exactly_one_side(self):
        with self.assertRaises(EntryError):
            register_command("d" * 32, "USD", BANK, INCOME, "2026-03-09", "both",
                             deposit=Decimal("1"), withdrawal=Decimal("1"))
        with self.assertRaises(EntryError):
            register_command("d" * 32, "USD", BANK, INCOME, "2026-03-09", "neither")

    def test_split_refuses_unbalanced_lines_and_names_the_difference(self):
        with self.assertRaises(EntryError) as raised:
            split_command("d" * 32, "USD", "2026-03-09", "split",
                          [(BANK, Decimal("-10"), ""), (INCOME, Decimal("4"), "")])
        self.assertIn("out of balance by 6.00", str(raised.exception))

    def test_balanced_split_builds_a_command_with_fixed_cent_text(self):
        command = split_command("d" * 32, "USD", "2026-03-09", "split",
                                [(BANK, Decimal("-10"), ""), (INCOME, Decimal("4"), ""), ("c" * 32, Decimal("6"), "")])
        self.assertEqual([s.value for s in command.splits], ["-10.00", "4.00", "6.00"])
        self.assertEqual(len(command.command_id), 36)


class RegisterPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name))
        self.addCleanup(self.win.close)

    def _register(self):
        self.win.open_page("transactions")
        return self.win.tabs.currentWidget()

    def test_demo_register_lists_saved_postings_with_running_balance(self):
        self.win.load_demo_company()
        page = self._register()
        self.assertIsInstance(page, RegisterPage)
        self.assertEqual(page.table.rowCount(), 2)
        self.assertEqual(page.table.item(1, 6).text(), "165.25")
        self.assertEqual(page.table.item(0, 1).text(), "not available")

    def test_entering_a_deposit_posts_and_shows_the_new_row(self):
        self.win.load_demo_company()
        page = self._register()
        page.entry_date.setText("2026-03-10")
        page.entry_description.setText("DEMO receipt: synthetic")
        page.entry_transfer.setCurrentIndex(page.entry_transfer.findData(INCOME))
        page.entry_deposit.setText("10")
        page.entry_deposit.setText("10.00")
        page._post_row()
        self.assertEqual(page.table.rowCount(), 3)
        self.assertEqual(page.table.item(2, 6).text(), "175.25")
        self.assertEqual(len(read_postings(CompanyStore(self.win.workspace.path))), 3)
        self.assertEqual(page.row_error.text(), "Saved.")

    def test_unbalanced_split_is_refused_next_to_the_row_and_not_posted(self):
        self.win.load_demo_company()
        page = self._register()
        before = len(read_postings(CompanyStore(self.win.workspace.path)))
        page.entry_date.setText("2026-03-10")
        page.entry_description.setText("bad split")
        page._split_lines = [(BANK, Decimal("-10"), ""), (INCOME, Decimal("4"), "")]
        page._post_row()
        self.assertIn("does not balance", page.row_error.text())
        self.assertEqual(len(read_postings(CompanyStore(self.win.workspace.path))), before)

    def test_bad_entry_text_is_shown_not_posted(self):
        self.win.load_demo_company()
        page = self._register()
        before = len(read_postings(CompanyStore(self.win.workspace.path)))
        page.entry_date.setText("2026-02-30")
        page.entry_transfer.setCurrentIndex(page.entry_transfer.findData(INCOME))
        page.entry_description.setText("x")
        page.entry_deposit.setText("5")
        page._post_row()
        self.assertIn("not a real calendar date", page.row_error.text())
        self.assertEqual(len(read_postings(CompanyStore(self.win.workspace.path))), before)

    def test_header_click_sorts_and_second_click_reverses(self):
        self.win.load_demo_company()
        page = self._register()
        page._sort_by(4)
        self.assertEqual((page._sort, page._descending), ("deposit", False))
        page._sort_by(4)
        self.assertEqual((page._sort, page._descending), ("deposit", True))
        page._sort_by(1)
        self.assertEqual(page._sort, "deposit")

    def test_real_company_without_engine_shows_not_available_and_posts_nothing(self):
        demo = services.load_demo(self.folder.name)
        real_path = Path(self.folder.name) / "Real.aera"
        real_path.write_bytes(demo.path.read_bytes())
        self.win.workspace = services.open_company(real_path, None)
        page = self._register()
        self.assertEqual(page.table.rowCount(), 0)
        self.assertIn("not available", page.notice.text())
        self.assertFalse(page.post_button.isEnabled())
        with self.assertRaises(entry_service.PostingRefused):
            entry_service.post_command(self.win.workspace, register_command(
                "d" * 32, "USD", BANK, INCOME, "2026-03-09", "x", deposit=Decimal("1")))


class SplitDialogTests(unittest.TestCase):
    def setUp(self):
        self.accounts = [(BANK, "Bank", "BANK"), (INCOME, "Income", "INCOME")]

    def test_dialog_refuses_to_accept_unbalanced_lines(self):
        dialog = SplitDialog(self.accounts, BANK)
        dialog.table.item(0, 1).setText("-10")
        dialog.table.item(1, 1).setText("4")
        dialog._accept()
        self.assertEqual(dialog.result(), 0)
        self.assertIn("out of balance by 6.00", dialog.error.text())
        self.assertIn("Difference: -6.00", dialog.difference.text())

    def test_dialog_accepts_balanced_lines(self):
        dialog = SplitDialog(self.accounts, BANK)
        dialog.table.item(0, 1).setText("-10")
        dialog.table.item(1, 1).setText("10")
        dialog._accept()
        self.assertEqual(dialog.result(), QDialog.Accepted)
        self.assertEqual(len(dialog.lines()), 2)


if __name__ == "__main__":
    unittest.main()


class JournalTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name))
        self.addCleanup(self.win.close)
        self.win.load_demo_company()

    def _journal(self):
        from aera.ui.journal import open_journal
        return open_journal(self.win)

    def _fill(self, page, rows):
        page.lines.setRowCount(0)
        for account, debit, credit in rows:
            page.add_line(account)
            row = page.lines.rowCount() - 1
            page.lines.item(row, 1).setText(debit)
            page.lines.item(row, 2).setText(credit)

    def test_totals_update_live_and_show_imbalance(self):
        from aera.ui.entries import journal_lines, journal_totals
        page = self._journal()
        self._fill(page, [(BANK, "10.00", ""), (INCOME, "", "4.00")])
        page.update_totals()
        self.assertEqual(page.totals.text(), "Debits 10.00   Credits 4.00")
        self.assertEqual(page.status.text(), "Out of balance by 6.00")
        self.assertEqual(journal_totals(journal_lines(page._rows())).difference, Decimal("6"))

    def test_unbalanced_entry_is_refused_and_not_posted(self):
        page = self._journal()
        before = len(read_postings(CompanyStore(self.win.workspace.path)))
        self._fill(page, [(BANK, "10.00", ""), (INCOME, "", "4.00")])
        page.description.setText("unbalanced")
        page.post()
        self.assertIn("does not balance", page.message.text())
        self.assertEqual(len(read_postings(CompanyStore(self.win.workspace.path))), before)

    def test_line_with_debit_and_credit_is_refused_by_line_number(self):
        page = self._journal()
        self._fill(page, [(BANK, "10.00", "10.00"), (INCOME, "", "10.00")])
        page.post()
        self.assertIn("Line 1: enter a debit or a credit, not both.", page.message.text())

    def test_balanced_entry_posts_and_clears(self):
        page = self._journal()
        before = len(read_postings(CompanyStore(self.win.workspace.path)))
        self._fill(page, [(BANK, "10.00", ""), (INCOME, "", "10.00")])
        page.description.setText("DEMO journal: synthetic")
        page.post()
        self.assertEqual(page.message.text(), "Saved.")
        self.assertEqual(len(read_postings(CompanyStore(self.win.workspace.path))), before + 1)
        self.assertEqual(page.lines.rowCount(), 2)

    def test_void_by_reversal_keeps_original_and_refuses_second_void(self):
        page = self._journal()
        saved = read_postings(CompanyStore(self.win.workspace.path))
        target = saved[0]["command_id"]
        for row in range(page.saved.rowCount()):
            if page.saved.item(row, 3).text() == target:
                page.saved.setCurrentCell(row, 0)
        from aera.ui import entry_service
        reversal = entry_service.reversal_for(self.win.workspace, target, "2026-03-20", "synthetic test")
        entry_service.post_command(self.win.workspace, reversal)
        after = read_postings(CompanyStore(self.win.workspace.path))
        self.assertEqual(len(after), len(saved) + 1)
        self.assertTrue(any(p["command_id"] == target for p in after))
        with self.assertRaises(entry_service.PostingRefused):
            entry_service.reversal_for(self.win.workspace, target, "2026-03-20", "again")

    def test_void_needs_a_reason(self):
        from aera.ui import entry_service
        target = read_postings(CompanyStore(self.win.workspace.path))[0]["command_id"]
        with self.assertRaises(entry_service.PostingRefused):
            entry_service.reversal_for(self.win.workspace, target, "2026-03-20", "  ")
