import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera.ui.hr_page import EmployeeDialog, HrPage, PtoDialog
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])


def employee_fields(**overrides):
    base = {"name": "Synthetic Employee", "role": "Clerk", "start_date": "2026-01-05", "end_date": "",
            "email": "synthetic@example.com", "phone": "", "status": "active", "note": ""}
    base.update(overrides)
    return base


def pto_fields(employee_id, **overrides):
    base = {"employee_id": employee_id, "date": "2026-02-01", "kind": "accrual", "hours": "8.00",
            "note": ""}
    base.update(overrides)
    return base


class HrPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def _page(self):
        self.win.load_demo_company()
        return HrPage(self.win)

    def test_no_company_message(self):
        page = HrPage(self.win)
        self.assertIn("No company is open", page.notice.text())
        self.assertEqual(page.table.rowCount(), 0)

    def test_add_employee_and_pto_updates_balance(self):
        page = self._page()
        employee = page.do_add_employee(employee_fields())
        self.assertIsNotNone(employee)
        self.assertEqual(page.table.rowCount(), 1)
        self.assertEqual(page.table.item(0, 0).text(), "Synthetic Employee")
        self.assertEqual(page.table.item(0, 4).text(), "active")
        self.assertEqual(page.table.item(0, 7).text(), "0.00")
        entry = page.do_add_pto(pto_fields(employee["employee_id"]))
        self.assertIsNotNone(entry)
        self.assertEqual(page.table.item(0, 7).text(), "8.00")
        self.assertEqual(page.pto_table.rowCount(), 1)
        self.assertEqual(page.pto_table.item(0, 1).text(), "accrual")
        self.assertEqual(page.pto_table.item(0, 2).text(), "8.00")
        self.assertIn("Nothing was posted", page.notice.text())
        page.do_add_pto(pto_fields(employee["employee_id"], kind="used", hours="3.00"))
        self.assertEqual(page.table.item(0, 7).text(), "5.00")
        self.assertEqual(page.pto_table.rowCount(), 2)

    def test_refusal_is_shown_and_nothing_is_saved(self):
        page = self._page()
        self.assertIsNone(page.do_add_employee(employee_fields(email="bad-email")))
        self.assertEqual(page.table.rowCount(), 0)
        self.assertIn("Email", page.notice.text())
        employee = page.do_add_employee(employee_fields())
        self.assertIsNone(page.do_add_pto(pto_fields(employee["employee_id"], kind="used", hours="1.00")))
        self.assertEqual(page.table.item(0, 7).text(), "0.00")
        self.assertIn("below zero", page.notice.text())
        page.do_add_pto(pto_fields(employee["employee_id"]))
        self.assertFalse(page.do_remove_employee(employee["employee_id"]))
        self.assertIn("PTO entries", page.notice.text())
        self.assertEqual(page.table.rowCount(), 1)
        page.do_add_pto(pto_fields(employee["employee_id"], kind="used", hours="8.00"))
        self.assertFalse(page.do_remove_pto(page.pto_table.item(0, 0).data(256)))
        self.assertIn("below zero", page.notice.text())
        self.assertEqual(page.table.rowCount(), 1)
        self.assertFalse(page.do_remove_pto("missing"))

    def test_select_update_status_remove(self):
        page = self._page()
        first = page.do_add_employee(employee_fields(name="First Synthetic"))
        second = page.do_add_employee(employee_fields(name="Second Synthetic", role="Manager"))
        page.do_add_pto(pto_fields(first["employee_id"]))
        page.do_add_pto(pto_fields(second["employee_id"], hours="4.00"))
        page.do_select_employee(first["employee_id"])
        self.assertEqual(page.pto_table.rowCount(), 1)
        self.assertEqual(page.selected_employee_id(), first["employee_id"])
        page.do_select_employee(second["employee_id"])
        self.assertEqual(page.pto_table.rowCount(), 1)
        updated = page.do_update_employee(second["employee_id"], employee_fields(name="Renamed Synthetic", role="Lead"))
        self.assertEqual(updated["name"], "Renamed Synthetic")
        self.assertEqual(page.table.item(1, 0).text(), "Renamed Synthetic")
        changed = page.do_set_status(second["employee_id"], "inactive")
        self.assertEqual(changed["status"], "inactive")
        self.assertEqual(page.table.item(1, 4).text(), "inactive")
        entry_id = page.selected_pto_id()
        self.assertTrue(page.do_remove_pto(entry_id))
        self.assertEqual(page.pto_table.rowCount(), 0)
        self.assertTrue(page.do_remove_employee(second["employee_id"]))
        self.assertEqual(page.table.rowCount(), 1)

    def test_select_unknown_employee(self):
        page = self._page()
        page.do_add_employee(employee_fields())
        self.assertIsNone(page.do_select_employee("missing"))
        self.assertIn("Select an employee", page.notice.text())

    def test_dialogs_return_their_values(self):
        dialog = EmployeeDialog()
        dialog.name.setText("Dialog Synthetic")
        dialog.role.setText("Analyst")
        dialog.start.setText("2026-03-01")
        dialog.email.setText("a@example.com")
        values = dialog.values()
        self.assertEqual(values["name"], "Dialog Synthetic")
        self.assertEqual(values["start_date"], "2026-03-01")
        self.assertEqual(values["status"], "active")
        self.assertEqual(values["end_date"], "")

        existing = {"name": "Saved", "role": "R", "start_date": "2026-01-01", "end_date": "2026-06-30",
                    "email": "", "phone": "", "status": "inactive", "note": "n"}
        edit = EmployeeDialog(existing)
        self.assertEqual(edit.values()["status"], "inactive")
        self.assertEqual(edit.values()["end_date"], "2026-06-30")

        pto = PtoDialog()
        pto.date.setText("2026-04-01")
        pto.kind.setCurrentIndex(pto.kind.findData("used"))
        pto.hours.setText("2.50")
        pto.note.setText("Synthetic note")
        self.assertEqual(pto.values("emp-1"), {"employee_id": "emp-1", "date": "2026-04-01",
                                               "kind": "used", "hours": "2.50", "note": "Synthetic note"})


if __name__ == "__main__":
    unittest.main()
