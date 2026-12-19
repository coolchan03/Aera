"""Overdue invoice detection, grouping, reminder PDF and reminder email. Synthetic data only."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from uuid import uuid4

from aera import collections_reminders as cr
from aera import email_send, party_book
from aera.collections_reminders import CollectionsError
from aera.email_send import EmailSettings
from aera.storage import CompanyStore


class FakeTransport:
    def __init__(self):
        self.calls = []

    def __call__(self, settings, password, message):
        self.calls.append((settings, password, message))


def _make_store(folder):
    path = Path(folder) / "synthetic.aera"
    CompanyStore.create(path, {"company_id": str(uuid4()), "name": "Synthetic Company"}, b"synthetic bytes")
    return CompanyStore(path)


class OverdueTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.store = _make_store(self.folder.name)
        self.customer = party_book.save_party(self.store, {
            "kind": "customer", "name": "Synthetic Customer", "address": "1 Test Way",
            "email": "customer@example.test", "phone": "", "default_terms": "Net 30"})["id"]
        self.other = party_book.save_party(self.store, {
            "kind": "customer", "name": "Other Customer", "address": "", "email": "",
            "phone": "", "default_terms": ""})["id"]
        self.vendor = party_book.save_party(self.store, {
            "kind": "vendor", "name": "Synthetic Vendor", "address": "", "email": "",
            "phone": "", "default_terms": ""})["id"]
        # INV-0001: due 2026-01-15 (Net 10 from 2026-01-05), open.
        self.open_doc = party_book.create_document(self.store, "AR", self.customer, "100.00", "2026-01-05",
                                                   terms="Net 10")
        # INV-0002: due 2026-01-10, part paid, balance 40.00.
        self.part_doc = party_book.create_document(self.store, "AR", self.customer, "100.00", "2026-01-01",
                                                   terms="Net 9")
        party_book.record_payment(self.store, self.part_doc, "60.00", "2026-01-15")
        # INV-0003: paid in full, not overdue.
        paid_doc = party_book.create_document(self.store, "AR", self.customer, "50.00", "2025-12-01",
                                              terms="Due on receipt")
        party_book.record_payment(self.store, paid_doc, "50.00", "2025-12-10")
        # INV-0004: other customer, no due date stored -> falls back to posted date 2026-01-20.
        self.no_due_doc = party_book.create_document(self.store, "AR", self.other, "25.00", "2026-01-20")
        # A bill is never in the customer overdue list.
        party_book.create_document(self.store, "AP", self.vendor, "70.00", "2025-11-01", terms="Net 1")

    def test_overdue_rows_sort_by_due_date_and_use_balance(self):
        rows = cr.overdue_invoices(self.store, "2026-02-01")
        self.assertEqual([r["number"] for r in rows], ["INV-0002", "INV-0001", "INV-0004"])
        part, whole, other = rows
        self.assertEqual(part["balance"], D("40.00"))
        self.assertEqual(part["total"], D("100.00"))
        self.assertEqual(part["days_overdue"], 22)
        self.assertEqual((part["due_on"], part["posted_on"]), ("2026-01-10", "2026-01-01"))
        self.assertEqual(whole["days_overdue"], 17)
        self.assertEqual(other["party_id"], self.other)
        self.assertEqual((other["due_on"], other["days_overdue"]), ("2026-01-20", 12))
        self.assertEqual(other["party_email"], "")

    def test_not_yet_due_and_min_days_are_excluded(self):
        # On 2026-01-15 the invoice due that day is not late; only the one due 2026-01-10 is.
        self.assertEqual([r["number"] for r in cr.overdue_invoices(self.store, "2026-01-15", min_days=1)],
                         ["INV-0002"])
        rows = cr.overdue_invoices(self.store, "2026-01-20", min_days=10)
        self.assertEqual([r["number"] for r in rows], ["INV-0002"])  # 10 days past due counts; 5 does not

    def test_bad_dates_and_min_days_are_refused(self):
        with self.assertRaises(CollectionsError):
            cr.overdue_invoices(self.store, "01/31/2026")
        with self.assertRaises(CollectionsError):
            cr.overdue_invoices(self.store, 20260201)
        for bad in (0, -3, 1.5, True, "1"):
            with self.assertRaises(CollectionsError):
                cr.overdue_invoices(self.store, "2026-02-01", min_days=bad)

    def test_by_party_groups_rows_and_totals(self):
        rows = cr.overdue_invoices(self.store, "2026-02-01")
        groups = cr.by_party(rows)
        self.assertEqual([g["party_name"] for g in groups], ["Synthetic Customer", "Other Customer"])
        first = groups[0]
        self.assertEqual([r["number"] for r in first["rows"]], ["INV-0002", "INV-0001"])
        self.assertEqual(first["total_balance"], D("140.00"))
        self.assertEqual(first["party_email"], "customer@example.test")
        self.assertEqual(groups[1]["total_balance"], D("25.00"))

    def test_reminder_pdf_has_text_and_no_invented_charges(self):
        from pypdf import PdfReader
        import io
        rows = cr.overdue_invoices(self.store, "2026-02-01")
        party = next(p for p in party_book.list_parties(self.store) if p["id"] == self.customer)
        pdf = cr.reminder_pdf("Synthetic Company", party, [r for r in rows if r["party_id"] == self.customer],
                              "2026-02-01")
        self.assertTrue(pdf.startswith(b"%PDF"))
        text = "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(pdf)).pages)
        self.assertIn("Synthetic Company", text)
        self.assertIn("Synthetic Customer", text)
        self.assertIn("INV-0001", text)
        self.assertIn("INV-0002", text)
        self.assertIn("140.00", text)
        lowered = text.lower()
        for word in ("fee", "interest", "court", "legal"):
            self.assertNotIn(word, lowered)
        with self.assertRaises(CollectionsError):
            cr.reminder_pdf("Synthetic Company", party, [], "2026-02-01")
        with self.assertRaises(CollectionsError):
            cr.reminder_pdf("Synthetic Company", party, rows, "not-a-date")


class ReminderEmailTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.config = Path(self.folder.name) / "config"
        self.store = _make_store(self.folder.name)
        self.customer = party_book.save_party(self.store, {
            "kind": "customer", "name": "Synthetic Customer", "address": "1 Test Way",
            "email": "customer@example.test", "phone": "", "default_terms": "Net 10"})["id"]
        party_book.create_document(self.store, "AR", self.customer, "100.00", "2026-01-05")
        email_send.save_email_settings(self.config, EmailSettings(host="smtp.example.test", port=587,
                                                                 security="starttls", username="",
                                                                 sender="billing@example.test"))
        self.transport = FakeTransport()

    def test_reminder_email_sends_pdf_to_party_address(self):
        result = cr.reminder_email(self.config, self.store, self.customer, "2026-02-01",
                                   transport=self.transport, environ={})
        self.assertEqual(result["to"], "customer@example.test")
        self.assertEqual(result["subject"], "Past due invoices from Synthetic Company")
        self.assertEqual(result["attachments"], ["reminder-Synthetic-Customer.pdf"])
        message = self.transport.calls[0][2]
        self.assertEqual(message["To"], "customer@example.test")
        attachment = list(message.iter_attachments())[0]
        self.assertTrue(attachment.get_payload(decode=True).startswith(b"%PDF"))
        body = message.get_body(preferencelist=("plain",)).get_content()
        self.assertIn("1 invoice(s) are past due as of 2026-02-01", body)
        self.assertIn("100.00", body)

    def test_missing_email_no_overdue_and_no_config_folder_are_refused(self):
        silent = party_book.save_party(self.store, {
            "kind": "customer", "name": "Silent Customer", "address": "", "email": "",
            "phone": "", "default_terms": ""})["id"]
        party_book.create_document(self.store, "AR", silent, "10.00", "2026-01-02", terms="Net 0")
        with self.assertRaisesRegex(CollectionsError, "email address"):
            cr.reminder_email(self.config, self.store, silent, "2026-02-01", transport=self.transport, environ={})
        with self.assertRaisesRegex(CollectionsError, "No overdue invoices"):
            cr.reminder_email(self.config, self.store, self.customer, "2026-01-01", transport=self.transport,
                              environ={})
        with self.assertRaises(CollectionsError):
            cr.reminder_email(None, self.store, self.customer, "2026-02-01", transport=self.transport, environ={})
        with self.assertRaises(CollectionsError):
            cr.reminder_email(self.config, self.store, "no-such-party", "2026-02-01", transport=self.transport,
                              environ={})
        self.assertEqual(self.transport.calls, [])


if __name__ == "__main__":
    unittest.main()
