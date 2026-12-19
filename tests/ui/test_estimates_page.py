import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import io
import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication
from pypdf import PdfReader

from aera import email_send, party_book
from aera.email_send import EmailSettings
from aera.storage import CompanyStore
from aera.ui.estimates_page import EstimateDialog, EstimatesPage
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])


def fields(customer_id, **overrides):
    base = {"customer_id": customer_id, "date": "2026-03-01", "expiry_date": "2026-03-31",
            "terms": "Net 30", "note": "",
            "lines": [{"description": "Synthetic work", "amount": "100.00"}]}
    base.update(overrides)
    return base


class EstimatesPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def _page(self):
        self.win.load_demo_company()
        store = CompanyStore(self.win.workspace.path)
        customer = party_book.save_party(store, {"kind": "customer", "name": "Synthetic Customer"})
        return EstimatesPage(self.win), customer

    def test_no_company_message(self):
        page = EstimatesPage(self.win)
        self.assertIn("No company is open", page.notice.text())

    def test_create_and_convert_flow(self):
        page, customer = self._page()
        record = page.do_create(fields(customer["id"]))
        self.assertIsNotNone(record)
        self.assertEqual(record["number"], "EST-0001")
        self.assertEqual(page.table.rowCount(), 1)
        self.assertEqual(page.table.item(0, 0).text(), "EST-0001")
        self.assertEqual(page.table.item(0, 1).text(), "Synthetic Customer")
        self.assertEqual(page.table.item(0, 5).text(), "100.00")
        invoice_id = page.do_convert(record["estimate_id"])
        self.assertTrue(invoice_id.startswith("INV-"))
        self.assertEqual(page.table.item(0, 4).text(), "converted")
        self.assertEqual(page.table.item(0, 6).text(), invoice_id)
        self.assertIn("not posted", page.notice.text())
        self.assertIsNone(page.do_convert(record["estimate_id"]))
        self.assertIn("already converted", page.notice.text())

    def test_update_status_remove_and_refusals(self):
        page, customer = self._page()
        first = page.do_create(fields(customer["id"]))
        second = page.do_create(fields(customer["id"], lines=[{"description": "Second", "amount": "25.00"}]))
        updated = page.do_update(first["estimate_id"],
                                 fields(customer["id"], lines=[{"description": "Changed", "amount": "12.50"}]))
        self.assertEqual(updated["total"], "12.50")
        self.assertEqual(page.do_set_status(second["estimate_id"], "expired")["status"], "expired")
        self.assertIsNotNone(page.do_select(first["estimate_id"]))
        self.assertTrue(page.do_remove(second["estimate_id"]))
        self.assertEqual(page.table.rowCount(), 1)
        self.assertFalse(page.do_remove("missing"))
        self.assertIsNone(page.do_create(fields(customer["id"], lines=[])))
        self.assertIn("line", page.notice.text().lower())
        self.assertEqual(page.table.rowCount(), 1)

    def test_dialog_values(self):
        dialog = EstimateDialog([{"id": "c1", "name": "Synthetic Customer"}])
        dialog.date.setText("2026-03-01")
        dialog.add_line("Extra", "15.00")
        dialog.lines.item(0, 1).setText("20.00")
        values = dialog.values()
        self.assertEqual(values["customer_id"], "c1")
        self.assertEqual(values["lines"], [{"description": "", "amount": "20.00"},
                                           {"description": "Extra", "amount": "15.00"}])


class FakeTransport:
    def __init__(self):
        self.calls = []

    def __call__(self, settings, password, message):
        self.calls.append((settings, password, message))


def _pdf_text(data):
    return "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages)


class EstimatePdfEmailTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def _page(self, email="customer@example.test"):
        self.win.load_demo_company()
        store = CompanyStore(self.win.workspace.path)
        customer = party_book.save_party(store, {"kind": "customer", "name": "Synthetic Customer",
                                                 "address": "1 Test Way", "email": email})
        page = EstimatesPage(self.win)
        record = page.do_create(fields(customer["id"]))
        return page, customer, record

    def _email_settings(self):
        email_send.save_email_settings(Path(self.win.config_folder),
                                       EmailSettings(host="smtp.example.test", port=587, security="starttls",
                                                     username="", sender="billing@example.test"))

    def test_pdf_bytes_and_save(self):
        page, _customer, record = self._page()
        data = page.do_pdf(record["estimate_id"])
        self.assertTrue(data.startswith(b"%PDF"))
        text = _pdf_text(data)
        for needle in ("ESTIMATE", "EST-0001", "Synthetic Customer", "Synthetic work", "100.00", "TOTAL",
                       "Not an invoice. Nothing has been posted to the ledger."):
            self.assertIn(needle, text)
        target = Path(self.folder.name) / "estimate.pdf"
        self.assertTrue(page.do_save_pdf(record["estimate_id"], target))
        self.assertTrue(target.read_bytes().startswith(b"%PDF"))
        self.assertIn("PDF saved to estimate.pdf", page.notice.text())

    def test_pdf_refusals(self):
        page, _customer, record = self._page()
        self.assertIsNone(page.do_pdf("missing"))
        self.assertIn("Not printed", page.notice.text())
        self.assertFalse(page.do_save_pdf(record["estimate_id"], Path(self.folder.name) / "no-dir" / "x.pdf"))
        self.assertIn("Not printed", page.notice.text())

    def test_no_company_pdf_and_email(self):
        page = EstimatesPage(self.win)
        self.assertIsNone(page.do_pdf("any"))
        self.assertIn("No company is open", page.notice.text())
        self.assertIsNone(page.do_email("any"))
        self.assertIn("No company is open", page.notice.text())

    def test_email_refused_without_settings(self):
        page, _customer, record = self._page()
        transport = FakeTransport()
        self.assertIsNone(page.do_email(record["estimate_id"], transport=transport))
        self.assertIn("Not emailed", page.notice.text())
        self.assertEqual(transport.calls, [])

    def test_email_refused_without_recipient(self):
        page, _customer, record = self._page(email="")
        self._email_settings()
        transport = FakeTransport()
        self.assertIsNone(page.do_email(record["estimate_id"], transport=transport))
        self.assertIn("email address", page.notice.text())
        self.assertEqual(transport.calls, [])
        self.assertIsNone(page.do_email("missing", transport=transport))
        self.assertIn("Not emailed", page.notice.text())

    def test_email_uses_customer_address_and_attaches_pdf(self):
        page, _customer, record = self._page()
        self._email_settings()
        transport = FakeTransport()
        result = page.do_email(record["estimate_id"], transport=transport)
        self.assertEqual(result["to"], "customer@example.test")
        self.assertEqual(result["attachments"], ["EST-0001.pdf"])
        self.assertIn("Emailed estimate EST-0001 to customer@example.test", page.notice.text())
        self.assertEqual(len(transport.calls), 1)
        _settings, _password, message = transport.calls[0]
        self.assertIn("Estimate EST-0001", message["Subject"])
        attachment = list(message.iter_attachments())[0]
        self.assertEqual(attachment.get_filename(), "EST-0001.pdf")
        body = attachment.get_payload(decode=True)
        self.assertTrue(body.startswith(b"%PDF"))
        self.assertIn("Synthetic work", _pdf_text(body))

    def test_email_override_recipient(self):
        page, _customer, record = self._page()
        self._email_settings()
        transport = FakeTransport()
        result = page.do_email(record["estimate_id"], "typed@example.test", transport=transport)
        self.assertEqual(result["to"], "typed@example.test")
        self.assertEqual(len(transport.calls), 1)


if __name__ == "__main__":
    unittest.main()
