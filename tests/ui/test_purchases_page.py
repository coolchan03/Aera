import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera import party_book, purchases
from aera.postings import read_postings
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.demo import DemoEngine
from aera.ui.purchases_page import ExpenseDialog, PurchaseOrderDialog, PurchasesPage, VendorCreditDialog
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])
BANK = DemoEngine.BANK
INCOME = DemoEngine.INCOME


class PurchasesPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)
        self.win.load_demo_company()
        self.vendor = services.save_party(self.win.workspace, {"kind": "vendor", "name": "Synthetic Supplies"})
        self.win.open_page("purchases")
        self.page = self.win.tabs.currentWidget()
        self.store = CompanyStore(self.win.workspace.path)

    def _po(self, **overrides):
        fields = {"vendor_id": self.vendor["id"], "date": "2026-03-01", "terms": "Net 30",
                  "lines": [["Paper", "10.00"], ["Toner", "5.50"]]}
        fields.update(overrides)
        return fields

    def test_page_opens_from_navigation_with_tables_and_buttons(self):
        self.assertIsInstance(self.page, PurchasesPage)
        self.assertIn("New purchase order...", self.page.buttons)
        self.assertIn("Convert to bill", self.page.buttons)
        self.assertIn("New vendor credit...", self.page.buttons)
        self.assertIn("New expense...", self.page.buttons)
        self.assertIn("Void expense", self.page.buttons)
        self.assertIn("[DEMO]", self.page.header.text())

    def test_create_po_then_convert_updates_tables_and_creates_bill(self):
        record = self.page.do_create_po(self._po())
        self.assertEqual(record["po_id"], "PO-0001")
        self.assertEqual(self.page.po_table.rowCount(), 1)
        self.assertEqual(self.page.po_table.item(0, 4).text(), "open")
        bill_id = self.page.do_convert_po(record["po_id"])
        self.assertEqual(bill_id, "BILL-0001")
        self.assertEqual(self.page.po_table.item(0, 4).text(), "converted")
        self.assertEqual(self.page.po_table.item(0, 5).text(), "BILL-0001")
        bills = party_book.list_documents(self.store, "AP")
        self.assertEqual([(b["id"], b["total"]) for b in bills], [("BILL-0001", "15.50")])
        self.assertIsNone(self.page.do_convert_po(record["po_id"]))
        self.assertIn("Not converted", self.page.notice.text())

    def test_vendor_credit_reduces_bill_balance(self):
        bill_id = services.create_document(self.win.workspace, "AP", self.vendor["id"], "50.00", "2026-03-01")
        record = self.page.do_create_credit({"vendor_id": self.vendor["id"], "bill_id": bill_id,
                                            "date": "2026-03-05", "amount": "20.00"})
        self.assertEqual(record["credit_id"], "VC-0001")
        self.assertEqual(self.page.credit_table.rowCount(), 1)
        self.assertEqual(self.page.credit_table.item(0, 4).text(), "BILL-0001")
        self.assertEqual(party_book.list_documents(self.store, "AP")[0]["balance"], "30.00")

    def test_create_expense_posts_and_void_reverses(self):
        before = len(read_postings(self.store))
        fields = {"date": "2026-03-02", "payee": "Synthetic Cafe", "memo": "",
                  "payment_account_id": BANK, "lines": [["Coffee", INCOME, "12.50"]]}
        record = self.page.do_create_expense(fields)
        self.assertEqual(record["status"], "posted")
        self.assertEqual(self.page.expense_table.rowCount(), 1)
        self.assertEqual(self.page.expense_table.item(0, 4).text(), "posted")
        self.assertIn("posted through the posting boundary", self.page.notice.text())
        self.assertEqual(len(read_postings(self.store)), before + 1)
        voided = self.page.do_void_expense(record["expense_id"], "wrong amount")
        self.assertEqual(voided["status"], "voided")
        self.assertEqual(self.page.expense_table.item(0, 4).text(), "voided")
        self.assertEqual(len(read_postings(self.store)), before + 2)
        self.assertIsNone(self.page.do_void_expense(record["expense_id"], "again"))
        self.assertIn("already voided", self.page.notice.text())

    def test_refusals_show_reason_and_save_nothing(self):
        self.assertIsNone(self.page.do_create_po(self._po(vendor_id="missing")))
        self.assertIn("vendor does not exist", self.page.notice.text())
        self.assertIsNone(self.page.do_create_po(self._po(lines=[])))
        self.assertEqual(self.page.po_table.rowCount(), 0)
        self.assertIsNone(self.page.do_create_expense(
            {"date": "2026-03-02", "payee": "Synthetic Cafe", "payment_account_id": BANK,
             "lines": [["Coffee", INCOME, "-1.00"]]}))
        self.assertEqual(self.page.expense_table.rowCount(), 0)
        self.page._on_convert_po()
        self.assertIn("Select a purchase order first", self.page.notice.text())

    def test_dialog_values(self):
        vendors = [self.vendor]
        po_dialog = PurchaseOrderDialog(vendors)
        po_dialog.lines.item(0, 0).setText("Paper")
        po_dialog.lines.item(0, 1).setText("10.00")
        po_dialog.add_line("Toner", "5.50")
        values = po_dialog.values()
        self.assertEqual(values["vendor_id"], self.vendor["id"])
        self.assertEqual(values["lines"], [["Paper", "10.00"], ["Toner", "5.50"]])

        accounts = [(BANK, "DEMO bank", "BANK"), (INCOME, "DEMO income", "INCOME")]
        expense_dialog = ExpenseDialog(accounts, vendors=vendors)
        self.assertEqual(expense_dialog.values()["vendor_id"], "")
        expense_dialog.vendor.setCurrentIndex(expense_dialog.vendor.findData(self.vendor["id"]))
        self.assertEqual(expense_dialog.values()["vendor_id"], self.vendor["id"])
        expense_dialog.payee.setText("Synthetic Cafe")
        expense_dialog.lines.item(0, 0).setText("Coffee")
        expense_dialog.lines.cellWidget(0, 1).setCurrentIndex(1)
        expense_dialog.lines.item(0, 2).setText("12.50")
        values = expense_dialog.values()
        self.assertEqual(values["payment_account_id"], BANK)
        self.assertEqual(values["lines"], [["Coffee", INCOME, "12.50"]])

        bill_id = services.create_document(self.win.workspace, "AP", self.vendor["id"], "50.00", "2026-03-01")
        credit_dialog = VendorCreditDialog(vendors, self.page._open_bills())
        index = credit_dialog.bill.findData(bill_id)
        self.assertGreaterEqual(index, 0)
        credit_dialog.bill.setCurrentIndex(index)
        self.assertEqual(credit_dialog.bill.currentData(), bill_id)

    def test_no_engine_refuses_expense_and_saves_nothing(self):
        self.win.workspace = replace(self.win.workspace, service=None)
        self.assertIsNone(self.page.do_create_expense(
            {"date": "2026-03-02", "payee": "Synthetic Cafe", "payment_account_id": BANK,
             "lines": [["Coffee", INCOME, "12.50"]]}))
        self.assertIn("native GnuCash engine", self.page.notice.text())
        self.assertEqual(purchases.list_expenses(self.store), [])


if __name__ == "__main__":
    unittest.main()
