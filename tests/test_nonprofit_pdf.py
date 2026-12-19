"""Donation receipt and year-end giving statement PDFs: bytes and extracted text. Synthetic data."""
import io
import unittest

from pypdf import PdfReader

from aera import nonprofit_pdf

DONOR = {"donor_id": "donor-1", "name": "Synthetic Donor & Co", "address": "1 Test Way\nTestville",
         "email": "donor@example.test", "phone": ""}
GIFT = {"gift_id": "gift-1", "receipt_number": "R-2026-0001", "donor_id": "donor-1", "date": "2026-03-04",
        "amount": "125.00", "fund": "General", "restriction": "unrestricted", "method": "check",
        "note": "Synthetic note"}
GIFTS = (
    GIFT,
    {"gift_id": "gift-2", "receipt_number": "R-2026-0002", "donor_id": "donor-1", "date": "2026-07-01",
     "amount": "74.50", "fund": "Building", "restriction": "temporarily restricted", "method": "card",
     "note": ""},
)


def text_of(data):
    reader = PdfReader(io.BytesIO(data))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


class NonprofitPdfTests(unittest.TestCase):
    def test_receipt_pdf_has_number_donor_amount_and_sentence(self):
        data = nonprofit_pdf.receipt_pdf("Synthetic Org", DONOR, GIFT)
        self.assertTrue(data.startswith(b"%PDF"))
        text = text_of(data)
        for expected in ("Synthetic Org", "Donation receipt", "R-2026-0001", "Synthetic Donor & Co",
                         "125.00", "General", "unrestricted", "check", "2026-03-04"):
            self.assertIn(expected, text)
        self.assertIn("No goods or services were provided in exchange for this contribution.", text)

    def test_statement_pdf_lists_gifts_and_total(self):
        data = nonprofit_pdf.statement_pdf("Synthetic Org", DONOR, GIFTS, "2026")
        self.assertTrue(data.startswith(b"%PDF"))
        text = " ".join(text_of(data).split())
        for expected in ("Synthetic Org", "Giving statement 2026", "Synthetic Donor & Co",
                         "R-2026-0001", "R-2026-0002", "125.00", "74.50", "199.50",
                         "temporarily restricted"):
            self.assertIn(expected, text)

    def test_statement_pdf_with_no_gifts_says_so(self):
        data = nonprofit_pdf.statement_pdf("Synthetic Org", DONOR, (), "2025")
        self.assertTrue(data.startswith(b"%PDF"))
        self.assertIn("No gifts recorded for this year.", text_of(data))


if __name__ == "__main__":
    unittest.main()
