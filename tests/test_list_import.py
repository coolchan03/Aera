"""Customers and vendors brought over from a spreadsheet or QuickBooks."""
import unittest

import test_sales_and_statements as base
from aera.list_import import ListImportError
from aera.ui import services

IIF = ("!CUST\tNAME\tBADDR1\tBADDR2\tPHONE1\tEMAIL\nCUST\tDana Lee\t1 Main St\tTown\t555-0100\tdana@example.test\n"
       "!VEND\tNAME\tADDR1\nVEND\tParts Co\t2 Side St\n")


class Tests(unittest.TestCase):
    setUp = base.Tests.setUp

    def names(self):
        return {(p["kind"], p["name"], p["address"]) for p in services.list_parties(self.ws)}

    def test_quickbooks_iif_and_reimport(self):
        self.assertEqual(services.import_parties(self.ws, IIF), (2, 0))
        self.assertEqual(services.import_parties(self.ws, IIF), (0, 2))
        self.assertLessEqual({("customer", "Dana Lee", "1 Main St, Town"), ("vendor", "Parts Co", "2 Side St")},
                             self.names())

    def test_csv_with_a_bad_row_imports_nothing(self):
        before = self.names()
        with self.assertRaises(ListImportError):
            services.import_parties(self.ws, "Name,Kind\nGood One,customer\nBad,supplier\n")
        with self.assertRaises(ListImportError):
            services.import_parties(self.ws, "Name,Email\nNo Kind,a@example.test\n")
        self.assertEqual(self.names(), before)
        self.assertEqual(services.import_parties(self.ws, "Vendor,Phone\nSteel Ltd,555-0101\n"), (1, 0))

    def test_desktop_button_imports_a_windows_file(self):
        import tempfile
        from pathlib import Path
        from PySide6.QtWidgets import QApplication
        from aera.ui import shell
        QApplication.instance() or QApplication([])
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        source = Path(folder.name) / "list.csv"
        source.write_bytes("Customer\nCaf\u00e9 Ren\u00e9\n".encode("cp1252"))
        window = shell.MainWindow(Path(folder.name) / "config")
        self.addCleanup(window.close)
        window._open(self.ws)
        window.open_page("parties")
        page = window.pages.get("parties") or window.tabs.currentWidget()
        page.import_list(str(source))
        self.assertEqual(page.notice.text(), "Added 1. Already there: 0.")

    def test_items_from_quickbooks_and_csv(self):
        from aera import terms
        from aera.storage import CompanyStore
        income = self.name("INCOME")
        iif = f"!INVITEM\tNAME\tPRICE\tACCNT\nINVITEM\tWidget\t1,250\tSales:{income}\nINVITEM\tOdd\t10%\tNowhere\n"
        self.assertEqual(services.import_parties(self.ws, iif), (2, 0))
        self.assertEqual(services.import_parties(self.ws, "Item,Price\nwidget,5\nBolt,0.5\n"), (1, 1))
        store = CompanyStore(self.ws.path)
        self.assertEqual(terms.product(store, "Widget"), ("1250.00", income))
        self.assertEqual(terms.product(store, "Odd"), ("", ""))
        self.assertEqual(terms.product(store, "Bolt"), ("0.50", ""))
        with self.assertRaises(ListImportError):
            services.import_parties(self.ws, "Item,Price\nNut,abc\n")


if __name__ == "__main__":
    unittest.main()
