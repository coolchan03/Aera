import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera.postings import read_postings
from aera.storage import CompanyStore
from aera.ui.recurring_page import RecurringPage, RecurringTemplateDialog
from aera.ui.shell import MainWindow
from aera.ui.demo import DemoEngine

APP = QApplication.instance() or QApplication([])
BANK = DemoEngine.BANK
INCOME = DemoEngine.INCOME


def fields(**changes):
    data = {"name": "Synthetic rent", "description": "Synthetic monthly rent",
            "lines": [[BANK, "-100.00"], [INCOME, "100.00"]], "frequency": "monthly",
            "next_date": "2026-01-31", "paused": False}
    data.update(changes)
    return data


class RecurringPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def _demo_page(self):
        self.win.load_demo_company()
        self.win.open_page("recurring")
        page = self.win.tabs.currentWidget()
        self.assertIsInstance(page, RecurringPage)
        return page

    def test_no_company_open_says_so_and_buttons_exist(self):
        self.win.open_page("recurring")
        page = self.win.tabs.currentWidget()
        self.assertIsInstance(page, RecurringPage)
        self.assertEqual(page.header.text(), "No company is open.")
        for label in ("New...", "Edit...", "Pause/Resume", "Enter now", "Delete"):
            self.assertIn(label, page.buttons)

    def test_create_lists_template_and_is_labelled_demo(self):
        page = self._demo_page()
        template = page.do_create(fields())
        self.assertIsNotNone(template)
        self.assertEqual(page.table.rowCount(), 1)
        self.assertEqual(page.table.item(0, 0).text(), "Synthetic rent")
        self.assertEqual(page.table.item(0, 1).text(), "2026-01-31")
        self.assertEqual(page.table.item(0, 2).text(), "Monthly")
        self.assertEqual(page.table.item(0, 3).text(), "Active")
        self.assertEqual(page.table.item(0, 4).text(), "-")
        self.assertIn("DEMO bank (synthetic) -100.00", page.table.item(0, 5).text())
        self.assertIn("[DEMO]", page.header.text())

    def test_enter_now_posts_and_updates_table_and_retry_adds_nothing(self):
        page = self._demo_page()
        baseline = len(read_postings(CompanyStore(self.win.workspace.path)))
        template = page.do_create(fields())
        result = page.do_enter(template["template_id"])
        self.assertFalse(result["replayed"])
        self.assertEqual(page.table.item(0, 1).text(), "2026-02-28")
        self.assertEqual(page.table.item(0, 4).text(), "2026-01-31")
        self.assertIn("Posted 2026-01-31", page.notice.text())
        self.assertEqual(len(read_postings(CompanyStore(self.win.workspace.path))), baseline + 1)
        retry = page.do_enter(template["template_id"], "2026-01-31")
        self.assertTrue(retry["replayed"])
        self.assertIn("Nothing new was posted", page.notice.text())
        self.assertEqual(len(read_postings(CompanyStore(self.win.workspace.path))), baseline + 1)

    def test_pause_refuses_enter_until_resumed(self):
        page = self._demo_page()
        baseline = len(read_postings(CompanyStore(self.win.workspace.path)))
        template = page.do_create(fields())
        self.assertIsNotNone(page.do_pause(template["template_id"], True))
        self.assertEqual(page.table.item(0, 3).text(), "Paused")
        self.assertIsNone(page.do_enter(template["template_id"]))
        self.assertIn("paused", page.notice.text())
        self.assertEqual(len(read_postings(CompanyStore(self.win.workspace.path))), baseline)
        self.assertIsNotNone(page.do_pause(template["template_id"], False))
        self.assertEqual(page.table.item(0, 3).text(), "Active")
        self.assertIsNotNone(page.do_enter(template["template_id"]))

    def test_update_delete_and_refusals_show_a_message(self):
        page = self._demo_page()
        template = page.do_create(fields())
        page.do_enter(template["template_id"])
        updated = page.do_update(template["template_id"], fields(name="Synthetic rent v2", next_date="2026-03-01"))
        self.assertEqual(updated["last_entered"], "2026-01-31")
        self.assertEqual(page.table.item(0, 0).text(), "Synthetic rent v2")
        self.assertEqual(page.table.item(0, 1).text(), "2026-03-01")
        self.assertIsNone(page.do_create(fields(name="")))
        self.assertIn("Not saved:", page.notice.text())
        self.assertIsNone(page.do_create(fields(lines=[[BANK, "-100.00"]])))
        self.assertIn("balance", page.notice.text())
        self.assertIsNone(page.do_enter("missing"))
        self.assertIn("No saved template", page.notice.text())
        self.assertFalse(page.do_delete("missing"))
        self.assertIn("Not deleted:", page.notice.text())
        self.assertTrue(page.do_delete(template["template_id"]))
        self.assertEqual(page.table.rowCount(), 0)

    def test_dialog_reads_fields_and_line_rows(self):
        accounts = [(BANK, "DEMO bank (synthetic)", "BANK"), (INCOME, "DEMO income (synthetic)", "INCOME")]
        dialog = RecurringTemplateDialog(accounts, None)
        self.assertEqual(dialog.lines.rowCount(), 2)
        dialog.name.setText("Synthetic rent")
        dialog.description.setText("Synthetic monthly rent")
        dialog.frequency.setCurrentIndex(dialog.frequency.findData("quarterly"))
        dialog.next_date.setText("2026-01-31")
        dialog.lines.cellWidget(0, 0).setCurrentIndex(dialog.lines.cellWidget(0, 0).findData(BANK))
        dialog.lines.cellWidget(0, 1).setText("-100.00")
        dialog.lines.cellWidget(1, 0).setCurrentIndex(dialog.lines.cellWidget(1, 0).findData(INCOME))
        dialog.lines.cellWidget(1, 1).setText("100.00")
        dialog.add_line(INCOME, "")
        self.assertEqual(dialog.values(), {
            "name": "Synthetic rent", "description": "Synthetic monthly rent", "frequency": "quarterly",
            "next_date": "2026-01-31", "lines": [[BANK, "-100.00"], [INCOME, "100.00"]]})

    def test_nav_lists_recurring_page(self):
        labels = [self.win.nav.item(i).text() for i in range(self.win.nav.count())]
        self.assertIn("Recurring", labels)


if __name__ == "__main__":
    unittest.main()
