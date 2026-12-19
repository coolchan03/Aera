import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pypdf import PdfReader
from PySide6.QtWidgets import QApplication

from aera import email_send
from aera.email_send import EmailSettings
from aera.ui import services
from aera.ui.purchases_page import PurchasesPage
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])


def pdf_text(data):
    reader = PdfReader(io.BytesIO(data))
    return " ".join("\n".join(page.extract_text() or "" for page in reader.pages).split())


class PurchaseOrderPdfUiTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.config = Path(self.folder.name) / "config"
        self.win = MainWindow(self.config)
        self.addCleanup(self.win.close)

    def _page(self, vendor_email="vendor@example.test"):
        self.win.load_demo_company()
        self.vendor = services.save_party(self.win.workspace, {
            "kind": "vendor", "name": "Synthetic Supplies", "address": "1 Test Way", "email": vendor_email})
        self.win.open_page("purchases")
        self.page = self.win.tabs.currentWidget()
        self.record = self.page.do_create_po({
            "vendor_id": self.vendor["id"], "date": "2026-03-01", "terms": "Net 30",
            "lines": [["Paper", "10.00"], ["Toner", "5.50"]]})
        return self.page

    def test_buttons_present_and_pdf_bytes_and_save(self):
        page = self._page()
        self.assertIn("Save PDF...", page.buttons)
        self.assertIn("Email PO...", page.buttons)
        data = page.do_pdf(self.record["po_id"])
        self.assertTrue(data.startswith(b"%PDF"))
        text = pdf_text(data)
        self.assertIn("PO-0001", text)
        self.assertIn("Synthetic Supplies", text)
        self.assertIn("15.50", text)
        self.assertIn("Not a bill", text)
        target = Path(self.folder.name) / "po.pdf"
        self.assertTrue(page.do_save_pdf(self.record["po_id"], target))
        saved = target.read_bytes()
        self.assertTrue(saved.startswith(b"%PDF"))
        self.assertEqual(pdf_text(saved), text)
        self.assertIn("PDF saved to po.pdf (PO-0001)", page.notice.text())
        self.assertIsNone(page.do_pdf("missing"))
        self.assertIn("Not prepared", page.notice.text())

    def test_email_refused_without_email_settings_or_address(self):
        page = self._page(vendor_email="")
        self.assertIsNone(page.do_email(self.record["po_id"]))
        self.assertIn("Add an email address on the vendor record", page.notice.text())
        page2 = self._page()
        self.assertIsNone(page2.do_email(self.record["po_id"]))
        self.assertIn("Not emailed", page2.notice.text())

    def test_email_success_sends_pdf_to_vendor_or_typed_recipient(self):
        page = self._page()
        email_send.save_email_settings(self.config, EmailSettings(
            host="smtp.example.test", port=2525, security="ssl", username="", sender="orders@example.test"))
        captured = {}

        def fake_send(config_folder, settings, *, to, subject, body, attachments=(), transport=None, environ=None):
            captured.update(config_folder=config_folder, to=to, subject=subject, body=body, attachments=attachments)
            return {"to": to, "subject": subject, "attachments": [name for name, _data in attachments]}

        with mock.patch.object(email_send, "send_email", side_effect=fake_send):
            result = page.do_email(self.record["po_id"])
        self.assertEqual(result["to"], "vendor@example.test")
        self.assertEqual(captured["to"], "vendor@example.test")
        self.assertIn("Purchase order PO-0001 from ", captured["subject"])
        self.assertIn("15.50", captured["body"])
        self.assertEqual(len(captured["attachments"]), 1)
        name, data = captured["attachments"][0]
        self.assertEqual(name, "PO-0001.pdf")
        self.assertTrue(data.startswith(b"%PDF"))
        self.assertIn("PO-0001", pdf_text(data))
        self.assertIn("Emailed purchase order PO-0001 to vendor@example.test", page.notice.text())
        with mock.patch.object(email_send, "send_email", side_effect=fake_send):
            result = page.do_email(self.record["po_id"], "other@example.test")
        self.assertEqual(result["to"], "other@example.test")

    def test_no_company_page_refuses(self):
        page = PurchasesPage(self.win)
        self.assertIsNone(page.do_pdf("PO-0001"))
        self.assertIn("No company is open", page.notice.text())
        self.assertFalse(page.do_save_pdf("PO-0001", Path(self.folder.name) / "x.pdf"))
        self.assertIsNone(page.do_email("PO-0001"))


if __name__ == "__main__":
    unittest.main()
