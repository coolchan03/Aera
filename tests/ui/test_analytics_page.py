import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera import party_book
from aera.company import CompanyService
from aera.company_records import update_group
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.analytics_page import AnalyticsPage
from aera.ui.demo import DemoEngine
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])

CHART = {
    "root_id": "root",
    "accounts": [
        {"account_id": "bank", "name": "Bank", "code": "1000", "account_type": "BANK",
         "parent_id": "root", "placeholder": False},
        {"account_id": "income", "name": "Sales", "code": "4000", "account_type": "INCOME",
         "parent_id": "root", "placeholder": False},
        {"account_id": "rent", "name": "Rent", "code": "5000", "account_type": "EXPENSE",
         "parent_id": "root", "placeholder": False},
    ],
    "cash_accounts": ["bank"],
}
POSTINGS = [
    {"command_id": "c1", "posted_on": "2026-01-10", "description": "Receipt",
     "splits": [["bank", "100.00"], ["income", "-100.00"]]},
    {"command_id": "c2", "posted_on": "2026-02-05", "description": "Rent",
     "splits": [["rent", "30.00"], ["bank", "-30.00"]]},
]


def _row_texts(table, row):
    return [table.item(row, column).text() for column in range(table.columnCount())]


class AnalyticsPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def test_no_company_shows_message(self):
        page = AnalyticsPage(self.win)
        self.assertIn("No company is open", page.status.text())
        self.assertEqual(page.trend_table.rowCount(), 0)
        self.assertEqual(page.ar_table.rowCount(), 0)

    def test_demo_company_shows_trend_and_summary(self):
        self.win.load_demo_company()
        page = AnalyticsPage(self.win)
        self.assertTrue(page.snapshot["has_data"])
        self.assertIn("[DEMO]", page.status.text())
        self.assertIn("165.25", page.summary.text())
        self.assertEqual(page.trend_table.rowCount(), 12)
        last = _row_texts(page.trend_table, page.trend_table.rowCount() - 1)
        self.assertEqual(last, ["2026-03", "165.25", "0.00", "165.25"])
        self.assertEqual(page.period_data["period"], "last_12_months")

    def test_period_switch_and_unknown_period(self):
        self.win.load_demo_company()
        page = AnalyticsPage(self.win)
        self.assertIsNotNone(page.do_refresh("this_quarter"))
        self.assertEqual(page.period_data["start"], "2026-01-01")
        self.assertEqual(page.period_data["end"], "2026-03-05")
        self.assertIsNone(page.do_refresh("last_week"))
        self.assertIn("Unknown period", page.notice.text())

    def test_empty_company_says_no_data_not_zeros(self):
        path = Path(self.folder.name) / "empty.aera"
        CompanyService(DemoEngine()).create(path, name="Empty")
        self.win._open(services.open_company(path, None))
        page = AnalyticsPage(self.win)
        self.assertFalse(page.snapshot["has_data"])
        self.assertIn("No data yet", page.summary.text())
        self.assertEqual(page.trend_table.rowCount(), 0)
        self.assertEqual(page.ar_table.rowCount(), 0)

    def test_company_with_postings_and_invoice_shows_all_tables(self):
        path = Path(self.folder.name) / "synthetic.aera"
        CompanyService(DemoEngine()).create(path, name="Synthetic Analytics")
        store = CompanyStore(path)
        update_group(store, "chart", dict, lambda _old: (CHART, None))
        update_group(store, "postings", list, lambda _old: (POSTINGS, None))
        customer = party_book.save_party(store, {"kind": "customer", "name": "Synthetic Customer"})
        party_book.create_document(store, "AR", customer["id"], "50.00", "2026-01-15")
        self.win._open(services.open_company(path, None))
        page = AnalyticsPage(self.win)
        self.assertTrue(page.snapshot["has_data"])
        self.assertIn("Income: 100.00", page.summary.text())
        self.assertIn("Expenses: 30.00", page.summary.text())
        self.assertIn("Net: 70.00", page.summary.text())
        jan = _row_texts(page.trend_table, page.trend_table.rowCount() - 2)
        self.assertEqual(jan, ["2026-01", "100.00", "0.00", "100.00"])
        feb = _row_texts(page.trend_table, page.trend_table.rowCount() - 1)
        self.assertEqual(feb, ["2026-02", "0.00", "30.00", "-30.00"])
        self.assertEqual(_row_texts(page.expense_table, 0), ["Rent", "30.00"])
        self.assertEqual(_row_texts(page.ar_table, 0),
                         ["Synthetic Customer", "0.00", "50.00", "0.00", "0.00", "0.00", "50.00"])
        self.assertEqual(page.ap_table.rowCount(), 0)


if __name__ == "__main__":
    unittest.main()
