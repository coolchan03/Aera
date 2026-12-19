import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera.ui.expense_reports_page import ExpenseReportsPage, ReportDialog
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])


def fields(**overrides):
    base = {"employee": "Synthetic Employee", "purpose": "Synthetic client visit", "date": "2026-03-05",
            "note": "",
            "lines": [
                {"date": "2026-03-04", "category": "Travel", "description": "Synthetic rail ticket",
                 "amount": "12.50"},
                {"date": "2026-03-05", "category": "Meals", "description": "Synthetic lunch",
                 "amount": "10.00"},
            ]}
    base.update(overrides)
    return base


class ExpenseReportsPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def _page(self):
        self.win.load_demo_company()
        return ExpenseReportsPage(self.win)

    def test_no_company_messages(self):
        page = ExpenseReportsPage(self.win)
        self.assertIn("No company is open", page.notice.text())
        self.assertIsNone(page.do_create(fields()))
        self.assertFalse(page.do_remove("x"))
        self.assertFalse(page.do_export(str(Path(self.folder.name) / "out.csv")))

    def test_create_shows_row_lines_and_total(self):
        page = self._page()
        record = page.do_create(fields())
        self.assertIsNotNone(record)
        self.assertEqual(page.table.rowCount(), 1)
        self.assertEqual(page.table.item(0, 0).text(), "ER-0001")
        self.assertEqual(page.table.item(0, 1).text(), "Synthetic Employee")
        self.assertEqual(page.table.item(0, 4).text(), "draft")
        self.assertEqual(page.table.item(0, 5).text(), "22.50")
        self.assertEqual(page.lines_table.rowCount(), 2)
        self.assertEqual(page.lines_table.item(1, 1).text(), "Meals")
        self.assertEqual(page.lines_table.item(1, 3).text(), "10.00")
        self.assertIn("ER-0001", page.notice.text())
        self.assertIn("Nothing was posted", page.notice.text())

    def test_refusal_shows_notice_and_saves_nothing(self):
        page = self._page()
        self.assertIsNone(page.do_create(fields(employee="")))
        self.assertEqual(page.table.rowCount(), 0)
        self.assertIn("Employee is required", page.notice.text())
        self.assertIsNone(page.do_create(fields(lines=[])))
        self.assertEqual(page.table.rowCount(), 0)

    def test_update_and_workflow_through_page(self):
        page = self._page()
        report = page.do_create(fields())
        rid = report["report_id"]
        updated = page.do_update(rid, {"purpose": "Updated visit",
                                       "lines": [{"date": "2026-03-06", "category": "Travel",
                                                  "description": "Synthetic taxi", "amount": "7.25"}]})
        self.assertIsNotNone(updated)
        self.assertEqual(page.lines_table.rowCount(), 1)
        self.assertEqual(page.table.item(0, 5).text(), "7.25")
        # approving before submit is refused
        self.assertIsNone(page.do_approve(rid, "2026-03-07"))
        self.assertIn("draft", page.notice.text())
        self.assertIsNotNone(page.do_submit(rid, "2026-03-07"))
        self.assertEqual(page.table.item(0, 4).text(), "submitted")
        self.assertIsNone(page.do_update(rid, {"purpose": "Nope"}))
        self.assertIn("draft", page.notice.text())
        self.assertFalse(page.do_remove(rid))
        self.assertIsNotNone(page.do_approve(rid, "2026-03-08"))
        self.assertEqual(page.table.item(0, 4).text(), "approved")
        reimbursed = page.do_reimburse(rid, "2026-03-09", "SYN-REF-1")
        self.assertIsNotNone(reimbursed)
        self.assertEqual(page.table.item(0, 4).text(), "reimbursed")
        self.assertIn("No payment was posted", page.notice.text())

    def test_refuse_reopen_remove_and_export(self):
        page = self._page()
        first = page.do_create(fields())
        second = page.do_create(fields(purpose="Second"))
        rid = first["report_id"]
        page.do_submit(rid, "2026-03-07")
        self.assertIsNotNone(page.do_refuse(rid, "2026-03-08"))
        self.assertEqual(page.table.item(0, 4).text(), "refused")
        self.assertIsNotNone(page.do_reopen(rid))
        self.assertEqual(page.table.item(0, 4).text(), "draft")
        self.assertTrue(page.do_remove(second["report_id"]))
        self.assertEqual(page.table.rowCount(), 1)
        path = Path(self.folder.name) / "reports.csv"
        self.assertTrue(page.do_export(path))
        text = path.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("Number,Employee,Date,Purpose,Status,Total\n"))
        self.assertIn("ER-0001,Synthetic Employee,2026-03-05,Synthetic client visit,draft,22.50", text)
        # selection actions still work after a click-like selection
        page.do_select(rid)
        self.assertEqual(page.selected_report_id(), rid)

    def test_dialog_values_and_lines(self):
        dialog = ReportDialog()
        dialog.employee.setText("Synthetic Employee")
        dialog.purpose.setText("Synthetic client visit")
        dialog.report_date.setText("2026-03-05")
        dialog.lines.setRowCount(0)
        dialog.add_line("2026-03-04", "Travel", "Synthetic rail ticket", "12.50")
        dialog.add_line("", "", "", "")
        values = dialog.values()
        self.assertEqual(values["employee"], "Synthetic Employee")
        self.assertEqual(values["date"], "2026-03-05")
        self.assertEqual(values["lines"], [{"date": "2026-03-04", "category": "Travel",
                                            "description": "Synthetic rail ticket", "amount": "12.50"}])
        existing = {"date": "2026-03-05", "employee": "Synthetic Employee", "purpose": "Synthetic",
                    "note": "n", "lines": [{"date": "2026-03-04", "category": "Travel",
                                             "description": "Ticket", "amount": "3.00"}]}
        edit = ReportDialog(existing)
        self.assertEqual(edit.values()["lines"], existing["lines"])
        self.assertEqual(edit.lines.rowCount(), 1)


if __name__ == "__main__":
    unittest.main()
