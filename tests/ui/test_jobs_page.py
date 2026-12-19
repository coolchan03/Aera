import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from aera.ui.jobs_page import CostDialog, JobDialog, JobsPage
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])


def job_fields(**overrides):
    base = {"name": "Synthetic remodel", "customer": "Synthetic Customer", "status": "open",
            "start_date": "2026-02-01", "end_date": "", "contract_amount": "1000.00", "note": ""}
    base.update(overrides)
    return base


def cost_fields(**overrides):
    base = {"date": "2026-02-10", "category": "Materials", "amount": "125.50",
            "description": "Synthetic lumber", "billable": True, "invoiced": False}
    base.update(overrides)
    return base


class JobsPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def _page(self):
        self.win.load_demo_company()
        return JobsPage(self.win)

    def test_no_company_message(self):
        page = JobsPage(self.win)
        self.assertIn("No company is open", page.notice.text())
        self.assertIsNone(page.do_add_job(job_fields()))

    def test_add_job_select_and_summary(self):
        page = self._page()
        job = page.do_add_job(job_fields())
        self.assertIsNotNone(job)
        self.assertEqual(page.table.rowCount(), 1)
        self.assertEqual(page.table.item(0, 0).text(), "Synthetic remodel")
        self.assertEqual(page.table.item(0, 2).text(), "open")
        self.assertEqual(page.table.item(0, 5).text(), "1000.00")
        self.assertIn("Nothing was posted", page.notice.text())
        cost = page.do_add_cost(cost_fields())
        self.assertIsNotNone(cost)
        self.assertEqual(page.costs.rowCount(), 1)
        self.assertEqual(page.costs.item(0, 1).text(), "Materials")
        self.assertEqual(page.costs.item(0, 3).text(), "125.50")
        self.assertEqual(page.table.item(0, 6).text(), "125.50")
        self.assertEqual(page.table.item(0, 7).text(), "874.50")
        self.assertIn("Contract: 1000.00", page.summary.text())
        self.assertIn("Billable not invoiced: 125.50", page.summary.text())
        self.assertIn("Materials: 125.50", page.summary.text())

    def test_mark_invoiced_toggle_and_status(self):
        page = self._page()
        job = page.do_add_job(job_fields())
        cost = page.do_add_cost(cost_fields())
        page.do_mark_invoiced(cost["cost_id"], True)
        self.assertEqual(page.costs.item(0, 5).text(), "yes")
        self.assertIn("Billable not invoiced: 0.00", page.summary.text())
        page.do_mark_invoiced(cost["cost_id"], False)
        self.assertEqual(page.costs.item(0, 5).text(), "no")
        page.do_set_status(job["job_id"], "closed")
        self.assertEqual(page.table.item(0, 2).text(), "closed")
        self.assertIsNone(page.do_set_status(job["job_id"], "paused"))
        self.assertIn("open or closed", page.notice.text())

    def test_remove_refusals_and_success(self):
        page = self._page()
        job = page.do_add_job(job_fields())
        cost = page.do_add_cost(cost_fields())
        self.assertFalse(page.do_remove_job(job["job_id"]))
        self.assertEqual(page.table.rowCount(), 1)
        self.assertIn("Remove those costs first", page.notice.text())
        self.assertTrue(page.do_remove_cost(cost["cost_id"]))
        self.assertEqual(page.costs.rowCount(), 0)
        self.assertTrue(page.do_remove_job(job["job_id"]))
        self.assertEqual(page.table.rowCount(), 0)
        self.assertFalse(page.do_remove_job("missing"))
        self.assertFalse(page.do_remove_cost("missing"))

    def test_refusals_save_nothing(self):
        page = self._page()
        self.assertIsNone(page.do_add_job(job_fields(contract_amount="-1")))
        self.assertEqual(page.table.rowCount(), 0)
        self.assertIn("Contract amount", page.notice.text())
        job = page.do_add_job(job_fields())
        self.assertIsNone(page.do_add_cost(cost_fields(amount="0")))
        self.assertEqual(page.costs.rowCount(), 0)
        self.assertIsNotNone(page.do_add_cost(cost_fields(billable=False)))
        self.assertEqual(page.costs.rowCount(), 1)
        nonbillable = page.costs.item(0, 0).data(Qt.UserRole)
        self.assertIsNone(page.do_mark_invoiced(nonbillable, True))
        self.assertIn("Only a billable", page.notice.text())
        self.assertIsNone(page.do_update_job("missing", job_fields()))

    def test_select_other_job_and_update(self):
        page = self._page()
        first = page.do_add_job(job_fields())
        second = page.do_add_job(job_fields(name="Synthetic second", contract_amount="50.00"))
        page.do_select_job(first["job_id"])
        page.do_add_cost(cost_fields())
        page.do_select_job(first["job_id"])
        self.assertEqual(page.costs.rowCount(), 1)
        page.do_select_job(second["job_id"])
        self.assertEqual(page.costs.rowCount(), 0)
        updated = page.do_update_job(second["job_id"], job_fields(name="Synthetic renamed", contract_amount="75.50"))
        self.assertEqual(updated["name"], "Synthetic renamed")
        self.assertEqual(page.table.rowCount(), 2)

    def test_dialogs_read_values(self):
        job_dialog = JobDialog()
        job_dialog.name.setText("Synthetic")
        job_dialog.start.setText("2026-02-01")
        values = job_dialog.values()
        self.assertEqual(values["status"], "open")
        self.assertEqual(values["name"], "Synthetic")
        cost_dialog = CostDialog()
        cost_dialog.date.setText("2026-02-10")
        cost_dialog.category.setText("Labor")
        cost_dialog.amount.setText("10.00")
        cost_dialog.billable.setChecked(True)
        cost_values = cost_dialog.values()
        self.assertTrue(cost_values["billable"])
        self.assertFalse(cost_values["invoiced"])


if __name__ == "__main__":
    unittest.main()
