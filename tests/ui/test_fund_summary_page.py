import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera import nonprofit_store
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine
from aera.ui.fund_summary_page import FundSummaryPage
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])


def gift_fields(donor_id, **overrides):
    fields = {"donor_id": donor_id, "date": "2026-03-04", "amount": "125.00", "fund": "General",
              "restriction": "unrestricted", "method": "check", "note": "",
              "deposit_account_id": DemoEngine.BANK, "revenue_account_id": DemoEngine.INCOME}
    fields.update(overrides)
    return fields


class FundSummaryPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def _setup(self):
        self.win.load_demo_company()
        store = CompanyStore(self.win.workspace.path)
        donor = nonprofit_store.save_donor(store, {"name": "Synthetic Donor", "address": "",
                                                   "email": "donor@example.test", "phone": ""})
        first = nonprofit_store.create_gift(store, gift_fields(donor["donor_id"]))
        return store, donor, first

    def test_no_company_message(self):
        page = FundSummaryPage(self.win)
        self.assertIn("No company is open", page.notice.text())
        self.assertIsNone(page.do_run(""))
        self.assertIn("No company is open", page.notice.text())

    def test_run_shows_rows_and_totals(self):
        store, donor, first = self._setup()
        nonprofit_store.create_gift(store, gift_fields(donor["donor_id"], amount="50.00",
                                                       fund="Building", date="2026-04-01",
                                                       restriction="temporarily restricted"))
        nonprofit_store.create_gift(store, gift_fields(donor["donor_id"], amount="10.00", date="2025-01-01"))
        page = FundSummaryPage(self.win)
        self.assertTrue(page.status.text().startswith("[DEMO] "))
        summary = page.do_run("2026")
        self.assertIsNotNone(summary)
        self.assertEqual(page.table.rowCount(), 2)
        self.assertEqual(page.table.item(0, 0).text(), "Building")
        self.assertEqual(page.table.item(0, 2).text(), "50.00")
        self.assertEqual(page.table.item(1, 0).text(), "General")
        self.assertEqual(page.table.item(1, 4).text(), "125.00")
        self.assertEqual(page.table.item(1, 5).text(), "1")
        self.assertEqual(page.table.item(1, 6).text(), "0")
        self.assertIn("total 175.00", page.totals.text())
        self.assertIn("Read 2 saved gifts", page.notice.text())
        all_years = page.do_run("")
        self.assertEqual(str(all_years["totals"]["total"]), "185.00")
        self.assertEqual(page.table.rowCount(), 2)
        self.assertIn("total 185.00", page.totals.text())

    def test_empty_and_refusal(self):
        self.win.load_demo_company()
        page = FundSummaryPage(self.win)
        summary = page.do_run("")
        self.assertEqual(summary["rows"], [])
        self.assertEqual(page.table.rowCount(), 0)
        self.assertIn("No saved gifts", page.notice.text())
        self.assertIsNone(page.do_run("26"))
        self.assertIn("Year must be four digits", page.notice.text())
        self.assertIsNone(page.do_run("1800"))
        self.assertEqual(page.table.rowCount(), 0)
        self.assertEqual(page.totals.text(), "")

    def test_export_csv(self):
        store, donor, first = self._setup()
        page = FundSummaryPage(self.win)
        path = Path(self.folder.name) / "funds.csv"
        self.assertFalse(page.do_export(path))
        self.assertIn("Run the summary first", page.notice.text())
        self.assertFalse(path.exists())
        page.do_run(2026)
        self.assertTrue(page.do_export(path))
        text = path.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("Fund,Unrestricted,Temporarily restricted"))
        self.assertIn("General,125.00,0.00,0.00,125.00,1,0,0.00", text)
        self.assertIn("TOTAL,125.00,0.00,0.00,125.00,1,0,0.00", text)
        self.assertTrue(page.do_export(path))


if __name__ == "__main__":
    unittest.main()
