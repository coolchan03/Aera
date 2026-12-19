import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera.ui.demo import DemoEngine
from aera.ui.prepaid_page import PrepaidDialog, PrepaidPage
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])
INCOME = DemoEngine.INCOME


def fields(**overrides):
    base = {"description": "Synthetic insurance", "payee": "Synthetic Co", "cost": "100.00",
            "start_date": "2026-01-31", "months": "3", "expense_account_id": INCOME,
            "prepaid_account_id": "", "note": ""}
    base.update(overrides)
    return base


class PrepaidPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def _page(self):
        self.win.load_demo_company()
        return PrepaidPage(self.win)

    def test_no_company_message(self):
        page = PrepaidPage(self.win)
        self.assertIn("No company is open", page.notice.text())

    def test_add_shows_row_and_schedule(self):
        page = self._page()
        record = page.do_add(fields())
        self.assertIsNotNone(record)
        self.assertEqual(page.table.rowCount(), 1)
        self.assertEqual(page.table.item(0, 0).text(), "Synthetic insurance")
        self.assertEqual(page.table.item(0, 4).text(), "100.00")
        self.assertEqual(page.schedule.rowCount(), 3)
        self.assertEqual([page.schedule.item(r, 2).text() for r in range(3)], ["33.33", "33.33", "33.34"])
        self.assertEqual(page.schedule.item(0, 1).text(), "2026-01-31")
        self.assertEqual(page.schedule.item(1, 1).text(), "2026-02-28")
        self.assertIn("Nothing was posted", page.notice.text())

    def test_select_update_and_remove(self):
        page = self._page()
        first = page.do_add(fields())
        second = page.do_add(fields(description="Synthetic rent", cost="50.00"))
        page.do_select(first["prepaid_id"])
        self.assertEqual(page.schedule.rowCount(), 3)
        updated = page.do_update(first["prepaid_id"], fields(cost="120.00", months="4"))
        self.assertEqual(updated["cost"], page._find(first["prepaid_id"])["cost"])
        page.do_select(second["prepaid_id"])
        self.assertEqual(page.schedule.rowCount(), 3)
        self.assertTrue(page.do_remove(second["prepaid_id"]))
        self.assertEqual(page.table.rowCount(), 1)
        self.assertFalse(page.do_remove("missing"))

    def test_refusal_is_shown_and_nothing_is_saved(self):
        page = self._page()
        self.assertIsNone(page.do_add(fields(cost="-1")))
        self.assertEqual(page.table.rowCount(), 0)
        self.assertIn("Cost", page.notice.text())
        self.assertIsNone(page.do_add(fields(months="0")))
        self.assertEqual(page.table.rowCount(), 0)

    def test_dialog_reads_accounts_and_values(self):
        accounts = [(INCOME, "DEMO income (synthetic)", "INCOME")]
        dialog = PrepaidDialog(accounts, None)
        dialog.description.setText("Synthetic")
        dialog.cost.setText("60.00")
        dialog.start.setText("2026-03-01")
        values = dialog.values()
        self.assertEqual(values["expense_account_id"], INCOME)
        self.assertEqual(values["prepaid_account_id"], "")
        self.assertEqual(values["months"], "12")


if __name__ == "__main__":
    unittest.main()
