import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera.ui.functional_page import FunctionalPage, PoolDialog
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])


def fields(**overrides):
    base = {"name": "Synthetic salaries", "amount": "100.00", "period": "2026", "note": "",
            "allocations": {"program": "60", "management": "25", "fundraising": "15"}}
    base.update(overrides)
    return base


class FunctionalPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def _page(self):
        self.win.load_demo_company()
        return FunctionalPage(self.win)

    def test_no_company_message(self):
        page = FunctionalPage(self.win)
        self.assertIn("No company is open", page.notice.text())
        self.assertIsNone(page.do_add(fields()))
        self.assertFalse(page.do_remove("x"))
        self.assertFalse(page.do_export(str(Path(self.folder.name) / "out.csv")))

    def test_add_shows_row_and_totals(self):
        page = self._page()
        pool = page.do_add(fields())
        self.assertIsNotNone(pool)
        self.assertEqual(page.table.rowCount(), 1)
        self.assertEqual(page.table.item(0, 0).text(), "Synthetic salaries")
        self.assertEqual(page.table.item(0, 2).text(), "100.00")
        self.assertEqual(page.table.item(0, 3).text(), "60.0000")
        self.assertEqual(page.table.item(0, 6).text(), "60.00")
        self.assertEqual(page.table.item(0, 8).text(), "15.00")
        self.assertIn("amount 100.00", page.totals.text())
        self.assertIn("program 60.00 (60.00%)", page.totals.text())
        self.assertIn("Nothing was posted", page.notice.text())

    def test_refusal_is_shown_and_nothing_saved(self):
        page = self._page()
        self.assertIsNone(page.do_add(fields(allocations={"program": "50", "management": "25",
                                                         "fundraising": "20"})))
        self.assertEqual(page.table.rowCount(), 0)
        self.assertIn("add up to 100", page.notice.text())
        self.assertIsNone(page.do_add(fields(amount="-5")))
        self.assertEqual(page.table.rowCount(), 0)

    def test_update_remove_and_summary_filter(self):
        page = self._page()
        first = page.do_add(fields())
        second = page.do_add(fields(name="Synthetic rent", amount="50.00", period="2025-Q4",
                                    allocations={"program": "100", "management": "0", "fundraising": "0"}))
        updated = page.do_update(first["pool_id"], fields(amount="200.00"))
        self.assertEqual(updated["amount"], D("200.00"))
        self.assertIn("amount 250.00", page.totals.text())
        year = page.do_summary("2026")
        self.assertEqual(len(year["rows"]), 1)
        self.assertEqual(page.table.rowCount(), 1)
        self.assertIn("period 2026", page.totals.text())
        everything = page.do_summary("")
        self.assertEqual(len(everything["rows"]), 2)
        self.assertEqual(page.table.rowCount(), 2)
        self.assertTrue(page.do_remove(second["pool_id"]))
        self.assertEqual(page.table.rowCount(), 1)
        self.assertFalse(page.do_remove("missing"))

    def test_export_csv(self):
        page = self._page()
        page.do_add(fields())
        target = Path(self.folder.name) / "functional.csv"
        self.assertTrue(page.do_export(str(target)))
        text = target.read_text(encoding="utf-8")
        self.assertIn("Synthetic salaries,2026,100.00,60.0000,60.00", text)
        self.assertIn("TOTAL,,100.00,,60.00,,25.00,,15.00", text)
        self.assertFalse(page.do_export(""))
        self.assertIn("Choose a file", page.notice.text())

    def test_dialog_has_no_default_percentages_and_checks_total(self):
        dialog = PoolDialog()
        self.assertEqual(dialog.values()["allocations"],
                         {"program": "", "management": "", "fundraising": ""})
        dialog.program.setText("60")
        dialog.management.setText("25")
        dialog.fundraising.setText("15")
        self.assertIn("add up to 100", dialog.check.text())
        dialog.fundraising.setText("10")
        self.assertIn("not 100", dialog.check.text())


if __name__ == "__main__":
    unittest.main()
