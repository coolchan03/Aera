"""Bank review: the import log, reversing a whole import and posting a loan payment from a line. Synthetic data."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera.bank_review import read_book
from aera.loans import LoanRecord
from aera.storage import CompanyStore
from aera.ui import entry_service, services
from aera.ui.banking import BankingPage
from aera.ui.shell import MainWindow
from tests.test_chart_accounts_controlled import ControlledLedgerEngine

APP = QApplication.instance() or QApplication([])
MAPPING = {"name": "b", "fields": {"date": "Date", "payee": "Payee", "amount": "Amount"}}
DATA = b"Date,Payee,Amount\n2027-02-01,Van loan,-1020.07\n2027-02-03,Supplies,-25.00\n"


class BankingImportsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        engine = ControlledLedgerEngine()
        self.win = MainWindow(Path(folder.name) / "config", engine=engine)
        self.addCleanup(self.win.close)
        self.ws = self.win.workspace = services.create_company(Path(folder.name) / "B.aera", "B", engine)
        rows = entry_service.accounts(self.ws)
        self.ids = {name: identity for identity, name, _kind in rows}
        self.expense = next(i for i, _n, k in rows if k == "EXPENSE")
        services.import_bank_file(self.ws, DATA, "b.csv", bank_account_id=self.ids["Operating bank"],
                                  granted_by="Alex", mapping=MAPPING)
        self.loan_line, self.supplies = [l.provider_id for l in read_book(CompanyStore(self.ws.path)).lines]
        self.page = BankingPage(self.win)

    def test_the_log_shows_the_file_and_a_whole_import_reverses(self):
        (line,) = self.page.import_log_lines()
        self.assertIn("CSV, 2 lines, by Alex", line)
        services.bank_categorise(self.ws, self.supplies, self.expense)
        services.bank_post(self.ws, self.supplies, actor="t")
        (record,) = services.list_bank_imports(self.ws)
        self.page.do_reverse_import(record["import_id"], "2027-02-28", "Wrong account")
        self.assertEqual(self.page.notice.text(), "Reversed 1 entry.")
        self.assertIn("Reversed on 2027-02-28: Wrong account", self.page.import_log_lines()[0])

    def test_a_loan_payment_posts_from_a_line_once_a_split_is_approved(self):
        services.save_loan(self.ws, LoanRecord("L-1", "Van", D("3000.00"), D("0.12"), 3, 12, "2027-02-01"))
        self.page.do_loan_payment(self.loan_line, "L-1", self.ids["Loans payable"], self.expense)
        self.assertIn("No automatic split is approved", self.page.notice.text())
        services.approve_loan_split_rule(self.ws, "L-1", amount="1020.07", approved_by="Alex", source="Loan agreement")
        self.page.do_loan_payment(self.loan_line, "L-1", self.ids["Loans payable"], self.expense)
        self.assertEqual(self.page.notice.text(), "Payment 1 is in the books: interest 30.00, principal 990.07. "
                                                  "The line is matched to it.")
        self.assertIn("Loan payment...", self.page.buttons)


if __name__ == "__main__":
    unittest.main()
