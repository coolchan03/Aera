"""Saved loans: payment frequency, due dates, and recording a scheduled payment once."""
import os
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from aera.loans import LoanError, LoanRecord, due_date
from aera.ui import entry_service, services
from aera.ui.sample_company import create
from tests.test_chart_accounts_controlled import ControlledLedgerEngine


class DueDateTests(unittest.TestCase):
    def dates(self, first, per_year, count=4):
        return [due_date(first, per_year, n) for n in range(1, count + 1)]

    def test_month_end_is_kept_after_a_short_month(self):
        self.assertEqual(self.dates("2027-01-31", 12), ["2027-01-31", "2027-02-28", "2027-03-31", "2027-04-30"])

    def test_every_frequency(self):
        self.assertEqual(self.dates("2027-01-08", 26, 3), ["2027-01-08", "2027-01-22", "2027-02-05"])
        self.assertEqual(self.dates("2027-01-08", 52, 2), ["2027-01-08", "2027-01-15"])
        self.assertEqual(self.dates("2027-01-15", 24), ["2027-01-15", "2027-01-30", "2027-02-15", "2027-02-28"])
        self.assertEqual(self.dates("2027-01-31", 24), ["2027-01-31", "2027-02-16", "2027-02-28", "2027-03-16"])
        self.assertEqual(self.dates("2027-01-15", 4, 2), ["2027-01-15", "2027-04-15"])
        self.assertEqual(self.dates("2027-01-15", 1, 2), ["2027-01-15", "2028-01-15"])

    def test_loans_saved_before_frequencies_are_monthly(self):
        old = {"loan_id": "L", "name": "Old", "principal": "100", "annual_rate": "0.05", "periods": 2}
        self.assertEqual(LoanRecord.from_dict(old).payments_per_year, 12)
        with self.assertRaises(LoanError):
            LoanRecord("L", "Bad", D("100"), D("0.05"), 2, 7)
        with self.assertRaises(LoanError):
            LoanRecord("L", "Bad", D("100"), D("0.05"), 2, 12, "soon")

    def test_biweekly_interest_uses_the_biweekly_rate(self):
        row = LoanRecord("L", "Bi", D("26000"), D("0.05"), 52, 26, "2027-01-08").schedule()[0]
        self.assertEqual(row.interest, D("50.00"))


class RecordPaymentTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ws = create(Path(folder.name) / "Loan.aera", ControlledLedgerEngine())
        ids = {name: identity for identity, name, _kind in entry_service.accounts(self.ws)}
        self.expense = next(i for i, _n, k in entry_service.accounts(self.ws) if k == "EXPENSE")
        self.accounts = {"loan_account": ids["Loans payable"], "interest_account": self.expense,
                         "paid_from": ids["Operating bank"]}

    def pay(self, number=1, **change):
        services.post_loan_payment(self.ws, "L-1", number, posted_on="2026-11-15", **{**self.accounts, **change})

    def test_payment_is_split_and_posts_once(self):
        row = services.loan_schedule(self.ws, "L-1")[0]
        self.assertEqual((row["due"], row["posted"]), ("2026-11-15", False))
        self.pay()
        posting = next(p for p in entry_service.saved_postings(self.ws) if "payment 1 of 36" in p["description"])
        self.assertEqual({a: D(v) for a, v in posting["splits"]}, {
            self.accounts["loan_account"]: row["principal"], self.expense: row["interest"],
            self.accounts["paid_from"]: -row["payment"]})
        self.assertTrue(services.loan_schedule(self.ws, "L-1")[0]["posted"])
        with self.assertRaisesRegex(ValueError, "already posted"):
            self.pay()

    def test_wrong_accounts_and_unknown_payments_are_refused(self):
        with self.assertRaisesRegex(ValueError, "interest account"):
            self.pay(interest_account=self.accounts["paid_from"])
        with self.assertRaisesRegex(ValueError, "not in the loan"):
            self.pay(number=99)
        self.assertFalse(services.loan_schedule(self.ws, "L-1")[0]["posted"])

    def test_desktop_dialog_records_the_next_payment(self):
        from PySide6.QtWidgets import QApplication
        from aera.ui.assets_page import LoanScheduleDialog
        self.app = QApplication.instance() or QApplication([])
        dialog = LoanScheduleDialog(self.ws, services.list_loans(self.ws)[0])
        dialog.record()
        self.assertIn("interest account", dialog.notice.text())  # nothing is guessed for interest
        dialog.interest_account.setCurrentIndex(dialog.interest_account.findData(self.expense))
        dialog.record()
        self.assertEqual(dialog.notice.text(), "Payment 1 is in the books.")
        self.assertEqual(dialog.table.currentRow(), 1)
