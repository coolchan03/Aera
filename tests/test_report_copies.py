"""Kept copies of reports, and entries by department and location, on the built-in engine."""
import os
import unittest
from decimal import Decimal as D

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from aera.company_records import update_group
from aera.postings import read_postings
from aera.storage import CompanyStore
from aera.ui import entry_service, services
from aera.web_screens import SCREENS
from tests import test_statement_reconcile as base

YEAR = ("2026-01-01", "2026-12-31")


class Tests(unittest.TestCase):
    setUp, post = base.Tests.setUp, base.Tests.post

    def test_a_copy_stays_as_it_was_and_says_when_the_books_moved(self):
        self.post("2026-01-02", "Sale", "100.00")
        made = services.keep_report(self.ws, "profit_and_loss", *YEAR, note="Sent to the accountant")
        self.assertEqual((made["number"], made["note"]), (1, "Sent to the accountant"))
        self.assertEqual(services.compare_kept_report(self.ws, 1)[0], ())
        self.post("2026-01-05", "Another sale", "40.00")
        rows, message = services.compare_kept_report(self.ws, 1)
        self.assertIn("have changed", message)
        self.assertIn(("Kept", "Net income", "", "100.00"), rows)
        self.assertIn(("Now", "Net income", "", "140.00"), rows)
        self.assertIn(["Net income", "", "100.00"], services.kept_report(self.ws, "1")["rows"])

    def test_an_altered_copy_and_a_payroll_report_are_refused(self):
        self.post("2026-01-02", "Sale", "100.00")
        services.keep_report(self.ws, "profit_and_loss", *YEAR)

        def alter(copies):
            copies[0]["rows"][-1][-1] = "999.00"
            return copies, None
        update_group(self.store, "report_copies", list, alter)
        with self.assertRaisesRegex(ValueError, "altered"):
            services.kept_report(self.ws, 1)
        with self.assertRaisesRegex(ValueError, "payroll"):
            services.keep_report(self.ws, "form_figures", *YEAR)

    def test_the_web_screen_keeps_shows_and_compares(self):
        self.post("2026-01-02", "Sale", "100.00")
        screen = SCREENS["reportcopies"]
        values = {f["name"]: f["default"] for f in screen.fields(self.ws)} | {"start": YEAR[0], "end": YEAR[1]}
        self.assertIn("number 1", screen.run(self.ws, "keep", values, {}, "A")["message"])
        self.assertEqual(screen.tables(self.ws)[0]["rows"][0][3], "A")
        self.assertIn(["Net income", "", "100.00"], screen.run(self.ws, "show", {"row": "1"}, {}, "A")["results"]["rows"])
        self.assertIn("same figures", screen.run(self.ws, "compare", {"row": "1"}, {}, "A")["message"])

    def test_the_desktop_page_keeps_shows_and_compares(self):
        from PySide6.QtWidgets import QApplication
        from aera.ui.reports_page import ReportsPage
        QApplication.instance() or QApplication([])
        self.post("2026-01-02", "Sale", "100.00")
        from PySide6.QtCore import QDate
        page = ReportsPage(type("Window", (), {"workspace": self.ws})())
        page.start.setDate(QDate(2026, 1, 1))
        page.end.setDate(QDate(2026, 12, 31))
        page.keep("first")
        self.assertIn("number 1", page.notice.text())
        page.compare_kept()
        self.assertIn("same figures", page.notice.text())
        page.show_kept()
        self.assertIn("kept", page.notice.text())
        self.assertGreater(page.table.rowCount(), 0)

    def test_profit_and_loss_by_department_and_location(self):
        first = self.post("2026-01-02", "Sale", "100.00")
        self.post("2026-01-03", "Sale [Location: North]", "40.00")
        services.set_entry_tags(self.ws, first, department="Service")
        by = lambda kind: services.run_report(self.ws, kind, *YEAR).rows
        self.assertEqual(by("by_department")[0][2], "Service")
        self.assertEqual(by("by_department")[-1][2:], ["100.00", "40.00", "140.00"])
        self.assertEqual(by("by_location")[0][2], "North")
        self.assertEqual(len(read_postings(CompanyStore(self.ws.path))), 2)  # tagging posts nothing


if __name__ == "__main__":
    unittest.main()
