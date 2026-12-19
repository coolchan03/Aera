import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from PySide6.QtWidgets import QApplication, QComboBox

from aera.postings import read_postings
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine
from aera.ui.expense_reports_page import ExpenseReportsPage, PostingDialog, ReportDialog
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])
EXPENSE = DemoEngine.INCOME
PAYMENT = DemoEngine.BANK


def fields(**overrides):
    base = {"employee": "Synthetic Employee", "purpose": "Synthetic client visit", "date": "2026-03-05",
            "note": "", "payment_account_id": PAYMENT,
            "lines": [
                {"date": "2026-03-04", "category": "Travel", "description": "Synthetic rail ticket",
                 "amount": "12.50", "account_id": EXPENSE},
                {"date": "2026-03-05", "category": "Meals", "description": "Synthetic lunch",
                 "amount": "10.00", "account_id": EXPENSE},
            ]}
    base.update(overrides)
    return base


class ExpenseReportPostingPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def _page(self):
        self.win.load_demo_company()
        return ExpenseReportsPage(self.win)

    def _approved(self, page, **overrides):
        data = fields(**overrides)
        record = page.do_create(data)
        rid = record["report_id"]
        page.do_submit(rid, "2026-03-06")
        page.do_approve(rid, "2026-03-07")
        return rid

    def test_post_reimbursement_posts_marks_row_and_repeat_adds_nothing(self):
        page = self._page()
        rid = self._approved(page)
        store = CompanyStore(self.win.workspace.path)
        before = len(read_postings(store))
        result = page.do_post_reimbursement(rid, "2026-03-09", "SYN-REF-1")
        self.assertIsNotNone(result)
        self.assertTrue(result["posted"])
        self.assertEqual(result["total"], D("22.50"))
        self.assertIn("Posted reimbursement for ER-0001", page.notice.text())
        self.assertIn(result["command_id"], page.notice.text())
        self.assertEqual(page.table.item(0, 4).text(), "reimbursed")
        self.assertEqual(page.table.item(0, 6).text(), "posted")
        postings = read_postings(store)
        self.assertEqual(len(postings), before + 1)
        self.assertEqual(postings[-1]["splits"], [[EXPENSE, "12.50"], [EXPENSE, "10.00"], [PAYMENT, "-22.50"]])
        self.assertEqual(postings[-1]["posted_on"], "2026-03-09")
        again = page.do_post_reimbursement(rid, "2026-03-09")
        self.assertEqual((again["posted"], again["already_posted"]), (False, True))
        self.assertIn("already posted", page.notice.text())
        self.assertEqual(len(read_postings(store)), before + 1)

    def test_missing_accounts_refused_and_nothing_posted(self):
        page = self._page()
        base = fields(payment_account_id="")
        base["lines"] = [dict(line) for line in base["lines"]]
        for line in base["lines"]:
            line.pop("account_id")
        rid = self._approved(page, **base)
        store = CompanyStore(self.win.workspace.path)
        before = len(read_postings(store))
        self.assertIsNone(page.do_post_reimbursement(rid, "2026-03-09"))
        self.assertIn("payment account", page.notice.text())
        self.assertEqual(page.table.item(0, 4).text(), "approved")
        self.assertEqual(page.table.item(0, 6).text(), "")
        self.assertIsNone(page.do_post_reimbursement(rid, "2026-03-09", payment_account_id=PAYMENT))
        self.assertIn("Line 1 (Travel)", page.notice.text())
        self.assertEqual(len(read_postings(store)), before)
        self.assertEqual(page.table.item(0, 6).text(), "")

    def test_wrong_status_and_no_company_refused(self):
        page = ExpenseReportsPage(self.win)
        self.assertIsNone(page.do_post_reimbursement("missing", "2026-03-09"))
        self.assertIn("No company is open", page.notice.text())
        page = self._page()
        draft = page.do_create(fields())
        self.assertIsNone(page.do_post_reimbursement(draft["report_id"], "2026-03-09"))
        self.assertIn("not approved", page.notice.text())
        self.assertEqual(page.table.item(0, 6).text(), "")
        self.assertIsNone(page.do_post_reimbursement(None, "2026-03-09"))
        self.assertIn("Select an expense report", page.notice.text())

    def test_dialog_account_combos_and_values(self):
        accounts = [(EXPENSE, "Synthetic expense", "INCOME"), (PAYMENT, "Synthetic bank", "BANK")]
        dialog = ReportDialog(None, None, accounts)
        dialog.employee.setText("Synthetic Employee")
        dialog.purpose.setText("Synthetic client visit")
        dialog.report_date.setText("2026-03-05")
        dialog.lines.setRowCount(0)
        dialog.add_line("2026-03-04", "Travel", "Synthetic rail ticket", "12.50", EXPENSE)
        dialog.add_line("2026-03-05", "Meals", "Synthetic lunch", "10.00")
        dialog.payment_account.setCurrentIndex(dialog.payment_account.findData(PAYMENT))
        values = dialog.values()
        self.assertEqual(values["payment_account_id"], PAYMENT)
        self.assertEqual(values["lines"][0]["account_id"], EXPENSE)
        self.assertNotIn("account_id", values["lines"][1])
        combo = dialog.lines.cellWidget(0, 4)
        self.assertIsInstance(combo, QComboBox)
        self.assertEqual(combo.currentData(), EXPENSE)
        existing = {"date": "2026-03-05", "employee": "Synthetic Employee", "purpose": "Synthetic",
                    "note": "", "payment_account_id": PAYMENT,
                    "lines": [{"date": "2026-03-04", "category": "Travel", "description": "Ticket",
                               "amount": "3.00", "account_id": EXPENSE}]}
        edit = ReportDialog(existing, None, accounts)
        self.assertEqual(edit.values()["payment_account_id"], PAYMENT)
        self.assertEqual(edit.values()["lines"][0]["account_id"], EXPENSE)
        posting = PostingDialog(accounts, existing)
        posting.on.setText("2026-03-09")
        posting.ref.setText("SYN-REF-1")
        self.assertEqual(posting.values(), {"on": "2026-03-09", "ref": "SYN-REF-1",
                                            "payment_account_id": PAYMENT})


if __name__ == "__main__":
    unittest.main()
