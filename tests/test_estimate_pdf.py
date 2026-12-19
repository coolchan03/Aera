"""Estimate PDF text: header, customer, lines, total, note, terms and the not-an-invoice footer."""
import io
import unittest

from pypdf import PdfReader

from aera.estimate_pdf import estimate_pdf


def _text(data):
    reader = PdfReader(io.BytesIO(data))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def estimate(**overrides):
    base = {"estimate_id": "e" * 32, "number": "EST-0007", "customer_id": "c1", "date": "2026-03-01",
            "expiry_date": "2026-03-31", "terms": "Net 30", "note": "Synthetic note text",
            "lines": [{"description": "Synthetic design work", "amount": "120.00"},
                      {"description": "Synthetic review", "amount": "30.00"}],
            "total": "150.00", "status": "open", "invoice_id": ""}
    base.update(overrides)
    return base


CUSTOMER = {"id": "c1", "name": "Synthetic Customer", "address": "1 Test Way", "email": "customer@example.test"}


class EstimatePdfTests(unittest.TestCase):
    def test_pdf_contains_header_customer_lines_and_total(self):
        data = estimate_pdf("Synthetic Company", estimate(), CUSTOMER)
        self.assertTrue(data.startswith(b"%PDF"))
        text = _text(data)
        for needle in ("Synthetic Company", "ESTIMATE", "Estimate EST-0007", "Synthetic Customer", "1 Test Way",
                       "customer@example.test", "2026-03-01", "2026-03-31", "Net 30", "Synthetic design work",
                       "120.00", "Synthetic review", "30.00", "TOTAL", "150.00", "Synthetic note text",
                       "Not an invoice. Nothing has been posted to the ledger."):
            self.assertIn(needle, text)

    def test_minimal_estimate_shows_not_set_fields(self):
        data = estimate_pdf("Synthetic Company", estimate(expiry_date="", terms="", note=""), CUSTOMER)
        text = _text(data)
        self.assertIn("Expires", text)
        self.assertIn("not set", text)
        self.assertNotIn("Synthetic note text", text)
        self.assertNotIn("Status:", text)

    def test_status_note_for_refused_or_converted(self):
        for status in ("refused", "expired", "converted"):
            text = _text(estimate_pdf("Synthetic Company", estimate(status=status), CUSTOMER))
            self.assertIn(f"Status: {status}", text)
            self.assertIn("not an open quote", text)

    def test_missing_customer_is_graceful(self):
        text = _text(estimate_pdf("Synthetic Company", estimate(), None))
        self.assertIn("(customer not found)", text)
        self.assertIn("Synthetic design work", text)

    def test_markup_is_escaped_not_rendered(self):
        record = estimate(lines=[{"description": "<b>not bold</b> & text", "amount": "5.00"}], total="5.00")
        text = _text(estimate_pdf("Synthetic Company", record, CUSTOMER))
        self.assertIn("<b>not bold</b> & text", text)


if __name__ == "__main__":
    unittest.main()
