import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera.ui import services
from aera.ui.shell import MainWindow
from aera.ui.vendor_tax_page import EligibilityDialog, VendorTaxPage, W9ReceiveDialog

APP = QApplication.instance() or QApplication([])
SHA = "b" * 64
VENDOR = {"kind": "vendor", "name": "Synthetic Vendor", "address": "", "email": "", "phone": "",
          "default_terms": ""}


class VendorTaxPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def _page_with_vendor(self):
        self.win.load_demo_company()
        vendor = services.save_party(self.win.workspace, VENDOR)
        page = VendorTaxPage(self.win)
        page.refresh()
        return page, vendor["id"]

    def test_no_company_message(self):
        page = VendorTaxPage(self.win)
        self.assertIn("No company is open", page.notice.text())

    def test_tracking_flow_and_refusals(self):
        page, vend = self._page_with_vendor()
        self.assertEqual(page.table.rowCount(), 1)
        self.assertEqual(page.table.item(0, 3).text(), "not tracked")
        self.assertIsNone(page.do_set_eligibility(vend, True, ""))
        self.assertIn("reason", page.notice.text())
        entry = page.do_set_eligibility(vend, True, "independent contractor")
        self.assertTrue(entry["eligible_1099"])
        self.assertEqual(page.table.item(0, 1).text(), "yes")
        self.assertIsNone(page.do_receive_w9(vend, "2026-02-01", SHA))
        self.assertIn("requested", page.notice.text())
        self.assertIsNotNone(page.do_request_w9(vend, "2026-01-10"))
        self.assertEqual(page.table.item(0, 3).text(), "requested")
        received = page.do_receive_w9(vend, "2026-02-01", SHA, "4321")
        self.assertEqual(received["w9_status"], "received")
        self.assertEqual(page.table.item(0, 6).text(), "4321")
        self.assertIsNone(page.do_mark_missing(vend, "2026-02-05"))
        self.assertEqual(page.table.item(0, 3).text(), "received")
        self.assertTrue(page.do_remove(vend))
        self.assertEqual(page.table.item(0, 3).text(), "not tracked")
        self.assertFalse(page.do_remove(vend))
        self.assertIsNotNone(page.do_request_w9(vend, "2026-03-01"))
        self.assertIsNotNone(page.do_mark_missing(vend, "2026-04-01"))
        self.assertEqual(page.table.item(0, 3).text(), "missing")

    def test_summary_uses_typed_threshold_and_saved_payments(self):
        page, vend = self._page_with_vendor()
        page.do_set_eligibility(vend, True, "contractor")
        bill = services.create_document(self.win.workspace, "AP", vend, "900.00", "2026-01-05")
        services.record_payment(self.win.workspace, bill, "700.00", "2026-03-10")
        page.refresh()
        self.assertEqual(page.table.item(0, 7).text(), "700.00")
        page.year.setText("2026")
        self.assertIsNone(page.do_summary("2026", "600.00", ""))
        self.assertIn("source", page.notice.text())
        self.assertEqual(page.summary_label.text(), "")
        summary = page.do_summary("2026", "600.00", "user rule 2026")
        self.assertIsNotNone(summary)
        self.assertIn("Synthetic Vendor", page.summary_label.text())
        self.assertIn("600.00", page.summary_label.text())
        self.assertIn("user rule 2026", page.summary_label.text())
        self.assertIn("No tax form", page.notice.text())
        self.assertIsNone(page.do_summary("bad", "600.00", "user rule 2026"))

    def test_paid_column_includes_paid_now_expenses_and_says_so(self):
        page, vend = self._page_with_vendor()
        bill = services.create_document(self.win.workspace, "AP", vend, "900.00", "2026-01-05")
        services.record_payment(self.win.workspace, bill, "100.00", "2026-03-10")
        self.win.open_page("purchases")
        purchases_page = self.win.tabs.currentWidget()
        record = purchases_page.do_create_expense({
            "date": "2026-05-01", "payee": "Synthetic Vendor", "payment_account_id": "a" * 32,
            "vendor_id": vend, "lines": [["Coffee", "b" * 32, "25.00"]]})
        self.assertIsNotNone(record)
        page.year.setText("2026")
        page.refresh()
        self.assertEqual(page.table.item(0, 7).text(), "125.00")
        self.assertIn("paid-now expenses", page.status.text())
        summary = page.do_summary("2026", "50.00", "user rule 2026")
        self.assertIsNotNone(summary)
        self.assertIn("125.00", page.summary_label.text())
        self.assertIn("paid-now expenses", page.notice.text())
        self.assertIn("refunds are not deducted", page.notice.text())

    def test_bad_year_shows_no_paid_totals(self):
        page, vend = self._page_with_vendor()
        page.year.setText("bad")
        page.refresh()
        self.assertIn("not valid", page.notice.text())
        self.assertEqual(page.table.item(0, 7).text(), "0.00")

    def test_dialogs_read_inputs(self):
        dialog = EligibilityDialog("Synthetic Vendor", None)
        dialog.eligible.setChecked(True)
        dialog.reason.setText("contractor")
        self.assertEqual(dialog.values(), (True, "contractor"))
        receive = W9ReceiveDialog("Synthetic Vendor")
        receive.received_on.setText("2026-02-01")
        receive.sha256.setText(SHA)
        receive.last_four.setText("1234")
        self.assertEqual(receive.values(),
                         {"received_on": "2026-02-01", "document_sha256": SHA, "last_four": "1234"})


if __name__ == "__main__":
    unittest.main()
