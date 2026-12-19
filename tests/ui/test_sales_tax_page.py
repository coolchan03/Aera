import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from PySide6.QtWidgets import QApplication

from aera import party_book, sales_tax_store
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.receivables_pages import DocumentsPage, HistoryPage
from aera.ui.sales_tax_page import ExemptionDialog, RateDialog, SalesTaxPage
from aera.ui.shell import MainWindow
from aera.ui.demo import DemoEngine

APP = QApplication.instance() or QApplication([])
PAYABLE = "c" * 32
RATE = {"name": "Synthetic City", "rate_percent": "8.25", "payable_account_id": None,
        "source_note": "Synthetic test rate, not a real jurisdiction"}


class SalesTaxPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def _demo_page(self):
        self.win.load_demo_company()
        page = SalesTaxPage(self.win)
        return page

    def test_no_company_message_and_buttons(self):
        page = SalesTaxPage(self.win)
        self.assertIn("No company is open", page.notice.text())
        self.assertIn("New rate...", page.buttons)
        self.assertIn("New exemption...", page.buttons)

    def test_rate_add_validate_toggle_remove(self):
        page = self._demo_page()
        self.assertTrue(page.status.text().startswith("[DEMO]"))
        payable = DemoEngine.BANK
        rate = page.do_save_rate(dict(RATE, payable_account_id=payable))
        self.assertIsNotNone(rate)
        self.assertEqual(page.rates.rowCount(), 1)
        self.assertEqual(page.rates.item(0, 0).text(), "Synthetic City")
        self.assertEqual(page.rates.item(0, 1).text(), "8.25")
        self.assertEqual(page.rates.item(0, 4).text(), "yes")
        self.assertIn("none yet", page.summary.text())
        self.assertIsNone(page.do_save_rate(dict(RATE, payable_account_id=payable)))  # duplicate name
        self.assertIn("already exists", page.notice.text())
        self.assertIsNone(page.do_save_rate(dict(RATE, name="No Source", source_note="",
                                                 payable_account_id=payable)))
        self.assertIn("Source note is required", page.notice.text())
        toggled = page.do_toggle_rate(rate["rate_id"])
        self.assertFalse(toggled["active"])
        self.assertEqual(page.rates.item(0, 4).text(), "no")
        self.assertTrue(page.do_toggle_rate(rate["rate_id"])["active"])
        self.assertTrue(page.do_remove_rate(rate["rate_id"]))
        self.assertEqual(page.rates.rowCount(), 0)
        self.assertFalse(page.do_remove_rate("missing"))

    def test_exemption_add_and_remove(self):
        page = self._demo_page()
        customer = services.save_party(self.win.workspace, {"kind": "customer",
                                                            "name": "Synthetic Customer"})
        page.refresh()
        exemption = page.do_add_exemption({"customer_id": customer["id"], "certificate": "CERT-1",
                                           "reason": "Synthetic exemption", "expires_on": "2026-12-31"})
        self.assertIsNotNone(exemption)
        self.assertEqual(page.exemptions.rowCount(), 1)
        self.assertEqual(page.exemptions.item(0, 0).text(), "Synthetic Customer")
        self.assertEqual(page.exemptions.item(0, 1).text(), "CERT-1")
        self.assertIsNone(page.do_add_exemption({"customer_id": "missing", "certificate": "C",
                                                 "reason": "x"}))
        self.assertIn("customer that exists", page.notice.text())
        self.assertTrue(page.do_remove_exemption(exemption["exemption_id"]))
        self.assertEqual(page.exemptions.rowCount(), 0)

    def test_dialogs_read_values(self):
        accounts = [(DemoEngine.BANK, "DEMO bank (synthetic)", "BANK"),
                    (DemoEngine.INCOME, "DEMO income (synthetic)", "INCOME")]
        rate_dialog = RateDialog(accounts, None)
        rate_dialog.name.setText("Synthetic City")
        rate_dialog.percent.setText("8.25")
        rate_dialog.payable.setCurrentIndex(rate_dialog.payable.findData(DemoEngine.BANK))
        rate_dialog.source.setText("Synthetic note")
        self.assertEqual(rate_dialog.values(), {"name": "Synthetic City", "rate_percent": "8.25",
                                                "payable_account_id": DemoEngine.BANK,
                                                "source_note": "Synthetic note", "active": True})
        exemption_dialog = ExemptionDialog([{"id": "c1", "name": "Synthetic Customer"}])
        exemption_dialog.certificate.setText("CERT-9")
        exemption_dialog.reason.setText("Synthetic")
        exemption_dialog.expires.setText("")
        self.assertEqual(exemption_dialog.values(), {"customer_id": "c1", "certificate": "CERT-9",
                                                     "reason": "Synthetic", "expires_on": ""})


class SalesTaxDocumentsUiTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name))
        self.addCleanup(self.win.close)
        path = Path(self.folder.name) / "synthetic.aera"
        CompanyStore.create(path, {"company_id": str(uuid4()), "name": "Synthetic Company"}, b"synthetic bytes")
        self.win.workspace = services.open_company(path)
        self.store = CompanyStore(path)
        self.customer_id = services.save_party(self.win.workspace, {
            "kind": "customer", "name": "Synthetic Customer", "default_terms": ""})["id"]
        self.rate = sales_tax_store.save_rate(self.store, dict(RATE, payable_account_id=PAYABLE))
        self.page = DocumentsPage(self.win)

    def test_invoice_with_selected_tax_saves_taxed_total_and_summary(self):
        self.page.doc_date.setText("2026-02-01")
        self.page.doc_amount.setText("100.00")
        self.page.add_line("Consulting", "100.00")
        index = self.page.doc_tax.findData(self.rate["rate_id"])
        self.assertGreaterEqual(index, 0)
        self.page.doc_tax.setCurrentIndex(index)
        self.page.create_document()
        self.assertIn("Created INV-0001", self.page.create_notice.text())
        row = services.list_documents(self.win.workspace)[0]
        self.assertEqual((row["subtotal"], row["tax_amount"], row["total"]), ("100.00", "8.25", "108.25"))
        self.assertEqual(self.page.table.item(0, 4).text(), "108.25")
        tax_page = SalesTaxPage(self.win)
        self.assertIn("Synthetic City (8.25%): 8.25 from 1 invoice(s)", tax_page.summary.text())
        history = HistoryPage(self.win.workspace, self.customer_id)
        out = Path(self.folder.name) / "taxed.pdf"
        self.assertEqual(history.do_print_document("INV-0001", out), out)
        self.assertTrue(out.read_bytes().startswith(b"%PDF"))

    def test_exempt_customer_shows_hint_and_refuses_tax(self):
        sales_tax_store.save_exemption(self.store, {"customer_id": self.customer_id, "certificate": "CERT-42",
                                                    "reason": "Synthetic exemption"})
        self.page.refresh()
        self.assertIn("CERT-42", self.page.tax_hint.text())
        self.page.doc_date.setText("2026-02-01")
        self.page.doc_amount.setText("100.00")
        self.page.doc_tax.setCurrentIndex(self.page.doc_tax.findData(self.rate["rate_id"]))
        self.page.create_document()
        self.assertIn("CERT-42", self.page.create_notice.text())
        self.assertEqual(services.list_documents(self.win.workspace), [])

    def test_bill_disables_the_tax_combo(self):
        services.save_party(self.win.workspace, {"kind": "vendor", "name": "Synthetic Vendor"})
        self.page.refresh()
        self.page.doc_kind.setCurrentIndex(self.page.doc_kind.findData("AP"))
        self.assertFalse(self.page.doc_tax.isEnabled())
        self.page.doc_kind.setCurrentIndex(self.page.doc_kind.findData("AR"))
        self.assertTrue(self.page.doc_tax.isEnabled())


if __name__ == "__main__":
    unittest.main()
