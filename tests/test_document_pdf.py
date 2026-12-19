"""Printed invoice, bill and statement PDFs from saved document records (synthetic data)."""
import io
import unittest

from pypdf import PdfReader

from aera import document_pdf

PARTY = {"name": "Synthetic Customer", "address": "1 Test Way\nTestville", "kind": "customer"}
VENDOR = {"name": "Synthetic Vendor", "address": "2 Supply Road", "kind": "vendor"}
DOCUMENT = {
    "id": "INV-0007", "number": "INV-0007", "kind": "AR", "label": "Invoice", "posted_on": "2026-01-05",
    "terms": "Net 30", "due_on": "2026-02-04", "total": "1000.00", "balance": "750.00",
    "lines": [("Consulting", "600.00"), ("Supplies", "400.00")],
}


def text_of(data):
    reader = PdfReader(io.BytesIO(data))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


class InvoicePdfTests(unittest.TestCase):
    def test_invoice_pdf_has_number_party_lines_totals_and_payments(self):
        data = document_pdf.invoice_pdf("Synthetic Company", DOCUMENT, PARTY,
                                        [{"posted_on": "2026-01-20", "payment_id": "PAY-0001", "amount": "250.00"}])
        self.assertTrue(data.startswith(b"%PDF"))
        text = text_of(data)
        for expected in ("Synthetic Company", "Invoice INV-0007", "Synthetic Customer", "1 Test Way",
                         "Net 30", "2026-02-04", "Consulting", "600.00", "Supplies", "400.00",
                         "1000.00", "250.00", "750.00", "PAY-0001"):
            self.assertIn(expected, text)

    def test_bill_without_lines_shows_the_bill_title_and_total(self):
        bill = {"id": "BILL-0002", "number": "BILL-0002", "kind": "AP", "posted_on": "2026-02-01",
                "total": "80.00", "balance": "80.00"}
        data = document_pdf.invoice_pdf("Synthetic Company", bill, VENDOR)
        self.assertTrue(data.startswith(b"%PDF"))
        text = text_of(data)
        for expected in ("Bill BILL-0002", "Synthetic Vendor", "80.00", "not set"):
            self.assertIn(expected, text)

    def test_markup_in_names_is_shown_literally(self):
        party = {"name": "A & B <Test>", "address": ""}
        data = document_pdf.invoice_pdf("C & D", DOCUMENT, party)
        text = text_of(data)
        self.assertIn("A & B <Test>", text)
        self.assertIn("C & D", text)


class StatementPdfTests(unittest.TestCase):
    def test_statement_lists_documents_and_totals(self):
        documents = [
            dict(DOCUMENT, label="Invoice"),
            {"id": "INV-0008", "number": "INV-0008", "kind": "AR", "label": "Invoice", "posted_on": "2026-02-10",
             "terms": "", "due_on": "", "total": "200.00", "balance": "200.00", "lines": []},
        ]
        data = document_pdf.statement_pdf("Synthetic Company", PARTY, documents, "2026-03-01")
        self.assertTrue(data.startswith(b"%PDF"))
        text = text_of(data)
        for expected in ("Statement", "As of 2026-03-01", "Synthetic Customer", "1 Test Way", "INV-0007",
                         "INV-0008", "750.00", "200.00", "1200.00", "950.00"):
            self.assertIn(expected, text)

    def test_statement_with_no_documents_says_so(self):
        data = document_pdf.statement_pdf("Synthetic Company", PARTY, [], "2026-03-01")
        self.assertTrue(data.startswith(b"%PDF"))
        self.assertIn("No invoices or bills on record.", text_of(data))


if __name__ == "__main__":
    unittest.main()
