"""Bank review loan dialog: suggestion, side-by-side schedule, manual override, automatic rule and retry.

Synthetic data only. Offscreen Qt with the controlled engine double.
"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from PySide6.QtWidgets import QApplication, QDialog

from aera import bank_review
from aera.loans import LoanRecord
from aera.storage import CompanyStore
from aera.ui import entry_service, services
from aera.ui.banking import BankingPage, LoanPaymentDialog
from aera.ui.shell import MainWindow
from tests.test_chart_accounts_controlled import ControlledLedgerEngine

APP = QApplication.instance() or QApplication([])
MAPPING = {"name": "b", "fields": {"date": "Date", "payee": "Payee", "amount": "Amount"}}
DATA = b"Date,Payee,Amount\n2027-02-01,Van loan,-1020.07\n2027-02-03,Supplies,-25.00\n"


class LoanDialogTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        engine = ControlledLedgerEngine()
        self.win = MainWindow(Path(folder.name) / "config", engine=engine)
        self.addCleanup(self.win.close)
        self.ws = self.win.workspace = services.create_company(Path(folder.name) / "L.aera", "L", engine)
        rows = entry_service.accounts(self.ws)
        self.ids = {name: identity for identity, name, _kind in rows}
        self.expense = next(identity for identity, _name, kind in rows if kind == "EXPENSE")
        services.save_loan(self.ws, LoanRecord("L-1", "Van", D("3000.00"), D("0.12"), 3, 12, "2027-02-01"))
        services.import_bank_file(self.ws, DATA, "b.csv", bank_account_id=self.ids["Operating bank"],
                                  granted_by="Alex", mapping=MAPPING)
        self.loan_line, self.supplies = [line.provider_id
                                         for line in bank_review.read_book(CompanyStore(self.ws.path)).lines]
        self.page = BankingPage(self.win)

    def dialog(self):
        dialog = LoanPaymentDialog(self.page, self.loan_line, self.page)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def fill_accounts(self, dialog):
        dialog.loan_account.setCurrentIndex(dialog.loan_account.findData(self.ids["Loans payable"]))
        dialog.interest_account.setCurrentIndex(dialog.interest_account.findData(self.expense))
        dialog.fee_account.setCurrentIndex(dialog.fee_account.findData(self.expense))
        dialog.escrow_account.setCurrentIndex(dialog.escrow_account.findData(self.ids["Equipment"]))

    def test_dialog_shows_suggestion_lender_schedule_and_split_side_by_side(self):
        self.assertIn("Looks like a loan payment", self.page.table.item(0, 2).toolTip())
        dialog = self.dialog()
        self.assertEqual(dialog.loan_combo.currentData(), "L-1")
        self.assertIn("suggested", dialog.loan_combo.currentText())
        self.assertIn("Suggested for this line", dialog.suggestion_label.text())
        self.assertIn("1020.07", dialog.suggestion_label.text())
        self.assertEqual(dialog.period_combo.currentData(), 1)
        self.assertEqual(dialog.period_combo.count(), 3)
        self.assertEqual(dialog.mode_combo.currentData(), "suggested")
        table = dialog.schedule_table
        self.assertEqual(table.rowCount(), 3)
        self.assertEqual([table.item(0, column).text() for column in range(8)],
                         ["1", "2027-02-01", "12%", "1020.07", "30.00", "990.07", "2009.93", "open"])
        self.assertEqual(table.item(1, 4).text(), "20.10")
        self.assertEqual(table.item(2, 5).text(), "1009.96")
        split = dialog.split_table
        self.assertEqual(split.rowCount(), 5)
        self.assertEqual([[split.item(row, column).text() for column in range(4)]
                          for row in range(split.rowCount())],
                         [["Interest", "30.00", "30.00", "0.00"],
                          ["Principal", "990.07", "990.07", "0.00"],
                          ["Fees", "0.00", "0.00", "0.00"],
                          ["Escrow", "0.00", "0.00", "0.00"],
                          ["Total payment", "1020.07", "1020.07", "0.00"]])
        self.assertIsNotNone(dialog.review)
        self.assertTrue(dialog.review.can_post, dialog.review.blockers)
        self.assertTrue(dialog.review.needs_approval)
        self.assertTrue(dialog.interest_edit.isReadOnly())
        self.assertFalse(dialog.fees_edit.isReadOnly())
        self.assertFalse(dialog.approve_button.isEnabled())
        self.assertIn("Approval needed", dialog.warning_label.text())
        dialog.approved_by.setText("Alex")
        dialog.source.setText("Loan agreement")
        self.assertTrue(dialog.approve_button.isEnabled())
        self.assertIn("Ready to approve", dialog.warning_label.text())
        self.assertEqual(self.page.table.rowCount(), 2)

    def test_manual_override_in_the_dialog_posts_once_and_retry_does_not_post_again(self):
        dialog = self.dialog()
        self.fill_accounts(dialog)
        dialog.approved_by.setText("Alex")
        dialog.source.setText("Lender statement")
        dialog.mode_combo.setCurrentIndex(dialog.mode_combo.findData("manual"))
        self.assertFalse(dialog.interest_edit.isReadOnly())
        self.assertFalse(dialog.principal_edit.isReadOnly())
        dialog.interest_edit.setText("25.00")
        dialog.principal_edit.setText("995.07")
        self.assertIsNotNone(dialog.review)
        self.assertTrue(dialog.review.can_post, dialog.review.blockers)
        self.assertIn("differs from the lender schedule", dialog.warning_label.text())
        self.assertIn("Manual split differs", dialog.warning_label.text())
        self.assertTrue(dialog.approve_button.isEnabled())
        values = dialog.values()
        dialog.approve_button.click()
        self.assertEqual(dialog.result(), QDialog.Accepted)
        self.assertIn("Payment 1 is in the books: interest 25.00, principal 995.07", self.page.notice.text())
        self.assertIn("Bank and loan sides tie out", self.page.notice.text())
        self.assertEqual(bank_review.read_book(CompanyStore(self.ws.path)).line(self.loan_line).status, "matched")
        self.assertEqual(len(entry_service.saved_postings(self.ws)), 1)
        retry = self.page.do_post_loan_review(self.loan_line, values)
        self.assertEqual(retry["status"], "already_posted")
        self.assertIn("already in the books. No new posting was made.", self.page.notice.text())
        self.assertEqual(len(entry_service.saved_postings(self.ws)), 1)

    def test_invalid_manual_total_keeps_post_disabled_and_writes_nothing(self):
        dialog = self.dialog()
        self.fill_accounts(dialog)
        dialog.approved_by.setText("Alex")
        dialog.source.setText("Statement")
        dialog.mode_combo.setCurrentIndex(dialog.mode_combo.findData("manual"))
        dialog.principal_edit.setText("980.07")
        self.assertIn("must add up to the bank payment 1020.07", dialog.warning_label.text())
        self.assertIsNotNone(dialog.review)
        self.assertFalse(dialog.review.can_post)
        self.assertFalse(dialog.approve_button.isEnabled())
        dialog.approve_button.click()
        self.assertEqual(len(entry_service.saved_postings(self.ws)), 0)
        self.assertEqual(bank_review.read_book(CompanyStore(self.ws.path)).line(self.loan_line).status, "unmatched")

    def test_automatic_rule_button_saves_the_rule_and_approve_posts_once(self):
        dialog = self.dialog()
        self.fill_accounts(dialog)
        dialog.mode_combo.setCurrentIndex(dialog.mode_combo.findData("automatic"))
        self.assertIsNotNone(dialog.review)
        self.assertFalse(dialog.review.can_post)
        self.assertIn("No approved automatic split rule", dialog.warning_label.text())
        self.assertFalse(dialog.approve_button.isEnabled())
        self.assertFalse(dialog.rule_button.isEnabled())
        dialog.approved_by.setText("Alex")
        dialog.source.setText("Loan agreement")
        self.assertTrue(dialog.rule_button.isEnabled())
        dialog.rule_button.click()
        self.assertIn("Automatic rule saved", dialog.notice.text())
        self.assertTrue(dialog.review.can_post, dialog.review.blockers)
        self.assertTrue(dialog.review.rule_matches)
        self.assertTrue(dialog.approve_button.isEnabled())
        self.assertEqual(dialog.split_table.item(4, 3).text(), "0.00")
        values = dialog.values()
        dialog.approve_button.click()
        self.assertEqual(dialog.result(), QDialog.Accepted)
        self.assertIn("Payment 1 is in the books: interest 30.00, principal 990.07, fees 0.00, escrow 0.00",
                      self.page.notice.text())
        self.assertIn("Bank and loan sides tie out", self.page.notice.text())
        self.assertEqual(len(entry_service.saved_postings(self.ws)), 1)
        self.assertIn("Loan payment...", self.page.buttons)
        again = self.page.do_post_loan_review(self.loan_line, values)
        self.assertEqual(again["status"], "already_posted")
        self.assertEqual(len(entry_service.saved_postings(self.ws)), 1)

    def test_a_second_line_that_duplicates_a_posted_line_is_blocked_in_the_dialog(self):
        duplicate = b"Date,Payee,Amount\n2027-02-01,Van loan,-1020.07\n2027-02-01,Van loan,-1020.07\n"
        self.win.workspace = services.create_company(Path(self.win.workspace.path).parent / "D.aera", "D",
                                                     ControlledLedgerEngine())
        ws = self.win.workspace
        rows = entry_service.accounts(ws)
        ids = {name: identity for identity, name, _kind in rows}
        expense = next(identity for identity, _name, kind in rows if kind == "EXPENSE")
        services.save_loan(ws, LoanRecord("L-1", "Van", D("3000.00"), D("0.12"), 3, 12, "2027-02-01"))
        services.import_bank_file(ws, duplicate, "b.csv", bank_account_id=ids["Operating bank"], granted_by="Alex",
                                  mapping=MAPPING)
        first, second = [line.provider_id for line in bank_review.read_book(CompanyStore(ws.path)).lines]
        page = BankingPage(self.win)
        page.do_post_loan_review(first, {"loan_id": "L-1", "period": 1, "mode": "suggested", "fees": "0",
                                        "escrow": "0", "manual": None, "loan_account": ids["Loans payable"],
                                        "interest_account": expense, "fee_account": expense,
                                        "escrow_account": ids["Equipment"], "approved_by": "Alex",
                                        "source": "Loan agreement"})
        self.assertEqual(len(entry_service.saved_postings(ws)), 1)
        dialog = LoanPaymentDialog(page, second, page)
        self.addCleanup(dialog.deleteLater)
        self.assertIn("Possible duplicate import", dialog.warning_label.text())
        self.assertIn("already matched", dialog.warning_label.text())
        self.assertIsNotNone(dialog.review)
        self.assertFalse(dialog.review.can_post)
        self.assertFalse(dialog.approve_button.isEnabled())


if __name__ == "__main__":
    unittest.main()
