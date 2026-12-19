import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from PySide6.QtWidgets import QApplication

from aera import arap_posting, party_book
from aera.models import AccountView
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.pay_bills_page import PayBillDialog, PayBillsPage
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])
COMPANY = str(uuid4())


def native_accounts(*types):
    return tuple(AccountView(str(uuid4()), COMPANY, "USD", 100, account_type) for account_type in types)


class FakeService:
    """Mimics CompanyService.post idempotency for the controlled payment posting path."""

    def __init__(self):
        self.accounts = native_accounts("RECEIVABLE", "PAYABLE", "INCOME", "EXPENSE", "BANK")
        self.posts = []
        self.receipts = {}
        self.generation = 0

    def inspect(self, path):
        snapshot = SimpleNamespace(metadata={"company_id": COMPANY}, generation=self.generation)
        return snapshot, SimpleNamespace(book=SimpleNamespace(accounts=self.accounts))

    def post(self, path, command, *, expected_generation, actor, approved):
        if command.command_id in self.receipts:
            return self.receipts[command.command_id]
        self.posts.append(command)
        receipt = SimpleNamespace(native_transaction_id=str(uuid4()))
        self.receipts[command.command_id] = receipt
        self.generation += 1
        return receipt


class PayBillsPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def _demo_page(self):
        self.win.load_demo_company()
        vendor = services.save_party(self.win.workspace, {"kind": "vendor", "name": "Synthetic vendor"})
        bill = services.create_document(self.win.workspace, "AP", vendor["id"], "40.00", "2026-03-01",
                                        terms="Net 30", lines=[("Synthetic parts", "40.00")])
        return PayBillsPage(self.win), vendor, bill

    def _controlled_page(self, folder):
        path = Path(folder) / "Synthetic.aera"
        CompanyStore.create(path, {"company_id": COMPANY, "name": "Synthetic", "currency": "USD",
                                   "fraction": 100}, b"synthetic-payload")
        store = CompanyStore(path)
        vendor = party_book.save_party(store, {"kind": "vendor", "name": "Synthetic vendor"})
        bill = party_book.create_document(store, "AP", vendor["id"], "40.00", "2026-03-01", terms="Net 30",
                                          lines=[("Synthetic parts", "40.00")])
        service = FakeService()
        workspace = services.Workspace(path=path, name="Synthetic", demo=False, service=service)
        window = SimpleNamespace(workspace=workspace)
        return PayBillsPage(window), store, bill, service, path

    def test_no_company_open(self):
        page = PayBillsPage(self.win)
        self.assertIn("No company is open", page.notice.text())
        self.assertIsNone(page.do_record_payment("BILL-0001", "10.00", "2026-03-05"))
        self.assertIn("No company is open", page.notice.text())

    def test_empty_state_with_demo_company(self):
        self.win.load_demo_company()
        page = PayBillsPage(self.win)
        self.assertEqual(page.table.rowCount(), 0)
        self.assertEqual(page.notice.text(), "No open vendor bills.")

    def test_record_payment_updates_balance_and_refusals_save_nothing(self):
        page, vendor, bill = self._demo_page()
        self.assertEqual(page.table.rowCount(), 1)
        self.assertEqual(page.table.item(0, 1).text(), "Synthetic vendor")
        self.assertEqual(page.table.item(0, 5).text(), "40.00")
        self.assertEqual(page.table.item(0, 6).text(), "no")
        payment_id = page.do_record_payment(bill, "10.00", "2026-03-05")
        self.assertTrue(payment_id.startswith("PAY-"))
        self.assertEqual(page.table.item(0, 5).text(), "30.00")
        self.assertEqual(page.payments_table.rowCount(), 1)
        self.assertEqual(page.payments_table.item(0, 0).text(), payment_id)
        self.assertEqual(page.payments_table.item(0, 2).text(), "10.00")
        self.assertIn("Payment", page.notice.text())
        # overpayment, zero and bad date are refused with a message and nothing changes
        before = page.table.item(0, 5).text()
        self.assertIsNone(page.do_record_payment(bill, "999.00", "2026-03-05"))
        self.assertIn("Not recorded", page.notice.text())
        self.assertEqual(page.table.item(0, 5).text(), before)
        self.assertIsNone(page.do_record_payment(bill, "0", "2026-03-05"))
        self.assertIsNone(page.do_record_payment(bill, "5.00", "not-a-date"))
        self.assertEqual(page.table.item(0, 5).text(), before)
        # paying the rest removes the bill from the open list
        self.assertIsNotNone(page.do_record_payment(bill, "30.00", "2026-03-06"))
        self.assertEqual(page.table.rowCount(), 0)
        self.assertIn("Payment PAY-", page.notice.text())
        self.assertIn("pending native", page.notice.text())

    def test_demo_company_posting_is_refused_with_message(self):
        page, vendor, bill = self._demo_page()
        result = page.do_pay(bill, "10.00", "2026-03-05", post=True)
        self.assertIsNotNone(result)
        self.assertFalse(result["posted"])
        self.assertIsNone(result["link"])
        self.assertIn("Demo companies do not post to a ledger", page.notice.text())
        self.assertEqual(page.table.item(0, 5).text(), "30.00")
        self.assertEqual(page.table.item(0, 6).text(), "no")

    def test_posting_path_with_controlled_service(self):
        page, store, bill, service, path = self._controlled_page(self.folder.name)
        vendor_id = page.bills[0]["vendor_id"]
        self.assertEqual(page.table.rowCount(), 1)
        # a payment cannot post before its bill is posted
        refused = page.do_pay(bill, "10.00", "2026-03-05", post=True)
        self.assertFalse(refused["posted"])
        self.assertIn("Not posted", page.notice.text())
        # the 10.00 payment stayed recorded (pending native), so 30.00 remains open
        self.assertEqual(page.table.item(0, 5).text(), "30.00")
        arap_posting.post_document(service, str(path), bill, actor="test")
        page.refresh()
        self.assertEqual(page.table.item(0, 6).text(), "yes")
        result = page.do_pay(bill, "30.00", "2026-03-06", post=True)
        self.assertTrue(result["posted"])
        self.assertIsNotNone(result["link"].native_transaction_id)
        self.assertIn("posted to the ledger as transaction", page.notice.text())
        self.assertEqual(page.table.rowCount(), 0)
        self.assertEqual(len(service.posts), 2)  # the bill and one payment journal
        history = party_book.party_history(store, vendor_id)
        self.assertEqual(len(history["payments"]), 2)
        posted = [p for p in history["payments"] if p["payment_id"] == result["payment_id"]]
        self.assertEqual(len(posted), 1)
        self.assertIn("posted native", posted[0]["ledger"])
        self.assertEqual(posted[0]["posted_on"], "2026-03-06")
        self.assertIn("posted native", str(party_book.list_documents(store, "AP")[0]["ledger"]))

    def test_dialog_defaults_to_open_balance(self):
        bill = {"number": "BILL-0001", "vendor_name": "Synthetic vendor", "balance": "40.00"}
        dialog = PayBillDialog(bill)
        self.assertEqual(dialog.values()["amount"], "40.00")
        dialog.amount.setText("12.50")
        dialog.date.setText("2026-03-07")
        self.assertEqual(dialog.values(), {"amount": "12.50", "posted_on": "2026-03-07"})


if __name__ == "__main__":
    unittest.main()
