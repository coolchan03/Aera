import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera import party_book
from aera.company import CompanyService
from aera.company_records import update_group
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.data_transfer_page import DataTransferPage, STATUS
from aera.ui.demo import DemoEngine
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])

CHART = {
    "root_id": "root",
    "accounts": [
        {"account_id": "bank", "name": "Checking", "code": "1000", "account_type": "BANK",
         "parent_id": "root", "placeholder": False},
        {"account_id": "income", "name": "Sales", "code": "4000", "account_type": "INCOME",
         "parent_id": "root", "placeholder": False},
    ],
    "cash_accounts": ["bank"],
}
POSTINGS = [{"command_id": "c1", "posted_on": "2026-01-10", "description": "Synthetic receipt",
             "splits": [["bank", "125.25"], ["income", "-125.25"]]}]


class DataTransferPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.win = MainWindow(self.root / "config")
        self.addCleanup(self.win.close)

    def _company(self):
        path = self.root / "synthetic.aera"
        CompanyService(DemoEngine()).create(path, name="Synthetic Transfer")
        store = CompanyStore(path)
        update_group(store, "chart", dict, lambda _old: (CHART, None))
        update_group(store, "postings", list, lambda _old: (POSTINGS, None))
        party_book.save_party(store, {"kind": "customer", "name": "Synthetic Customer",
                                      "address": "1 Test Way", "email": "c@example.test"})
        party_book.save_party(store, {"kind": "vendor", "name": "Synthetic Vendor"})
        self.win._open(services.open_company(path, None))
        return store

    def test_no_company_says_so_and_disables_buttons(self):
        page = DataTransferPage(self.win)
        self.assertEqual(page.status.text(), STATUS)
        self.assertIn("No company is open", page.notice.text())
        self.assertFalse(any(button.isEnabled() for button in page.buttons.values()))
        for label in ("Export IIF...", "Export customers CSV...", "Export vendors CSV...",
                      "Import customers CSV...", "Import vendors CSV..."):
            self.assertIn(label, page.buttons)
        self.assertIsNone(page.do_export_iif(self.root / "x.iif"))

    def test_demo_company_is_labelled_demo(self):
        self.win.load_demo_company()
        page = DataTransferPage(self.win)
        self.assertTrue(page.status.text().startswith("[DEMO] "))
        target = self.root / "demo.iif"
        self.assertEqual(page.do_export_iif(target), target)
        self.assertIn("!HDR\tPROD\tAera", target.read_text(encoding="utf-8"))

    def test_export_iif_and_csv_write_files_from_saved_data(self):
        self._company()
        page = DataTransferPage(self.win)
        iif = self.root / "export.iif"
        self.assertEqual(page.do_export_iif(iif), iif)
        self.assertIn("Exported IIF to export.iif", page.notice.text())
        text = iif.read_text(encoding="utf-8")
        self.assertIn("TRNS\tGENERAL JOURNAL\t01/10/2026\tChecking\t125.25\tSynthetic receipt", text)
        self.assertIn("CUST\tSynthetic Customer\t1 Test Way", text)
        customers = self.root / "customers.csv"
        self.assertEqual(page.do_export_csv("customers", customers), customers)
        self.assertIn("Synthetic Customer", customers.read_text(encoding="utf-8"))
        vendors = self.root / "vendors.csv"
        self.assertEqual(page.do_export_csv("vendors", vendors), vendors)
        self.assertIn("Synthetic Vendor", vendors.read_text(encoding="utf-8"))
        self.assertNotIn("Synthetic Vendor", customers.read_text(encoding="utf-8"))

    def test_import_csv_adds_party_and_refuses_duplicates(self):
        store = self._company()
        page = DataTransferPage(self.win)
        text = ("kind,name,address,email,phone,default_terms\n"
                "customer,Imported Customer,2 New Road,,,Net 15\n")
        saved = page.do_import_csv("customers", text)
        self.assertEqual([p["name"] for p in saved], ["Imported Customer"])
        self.assertIn("Imported 1 customers record(s)", page.notice.text())
        self.assertIn("Imported Customer", [p["name"] for p in party_book.list_parties(store)])
        again = page.do_import_csv("customers", text)
        self.assertIsNone(again)
        self.assertIn("already exists", page.notice.text())
        self.assertIsNone(page.do_import_csv("vendors", text))
        self.assertIn("this file imports vendor", page.notice.text())

    def test_refusals_show_a_message(self):
        self._company()
        page = DataTransferPage(self.win)
        self.assertIsNone(page.do_export_iif(self.root))  # a directory path
        self.assertIn("IIF not exported", page.notice.text())
        self.assertIsNone(page.do_export_csv("other", self.root / "x.csv"))
        self.assertIsNone(page.do_import_csv("customers", "bad,header\n1,2\n"))
        self.assertIn("List not imported", page.notice.text())


if __name__ == "__main__":
    unittest.main()
