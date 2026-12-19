"""Purchase order PDF: pure PDF bytes from saved purchase order and vendor values. Synthetic only."""
import io
import unittest

from pypdf import PdfReader

from aera.purchase_order_pdf import purchase_order_pdf

PO = {"po_id": "PO-0001", "number": "PO-0001", "vendor_id": "v-1", "date": "2026-03-01",
      "terms": "Net 30", "due_on": "2026-03-31", "lines": [["Paper", "10.00"], ["Toner", "5.50"]],
      "total": "15.50", "status": "open", "bill_id": ""}
VENDOR = {"id": "v-1", "name": "Synthetic Supplies", "address": "1 Test Way"}


def text_of(data):
    reader = PdfReader(io.BytesIO(data))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


class PurchaseOrderPdfTests(unittest.TestCase):
    def test_pdf_contains_order_fields_lines_total_and_footer(self):
        data = purchase_order_pdf("Synthetic Company", PO, VENDOR)
        self.assertTrue(data.startswith(b"%PDF"))
        text = " ".join(text_of(data).split())
        for piece in ("Synthetic Company", "PURCHASE ORDER", "PO-0001", "Synthetic Supplies",
                      "1 Test Way", "2026-03-01", "Net 30", "2026-03-31", "Paper", "10.00",
                      "Toner", "5.50", "TOTAL", "15.50", "open",
                      "Not a bill. This purchase order has not been posted to the ledger."):
            self.assertIn(piece, text)

    def test_missing_vendor_is_shown_not_guessed(self):
        data = purchase_order_pdf("Synthetic Company", PO, None)
        text = " ".join(text_of(data).split())
        self.assertIn("(vendor not found)", text)
        self.assertIn("PO-0001", text)

    def test_note_shown_when_present_and_markup_shown_literally(self):
        po = dict(PO, note="Deliver <dock 2> & call first", terms="", due_on="")
        text = " ".join(text_of(purchase_order_pdf("Synthetic Company", po, VENDOR)).split())
        self.assertIn("Deliver <dock 2> & call first", text)
        markup = dict(PO, note="<b>bold</b> markup")
        marked = " ".join(text_of(purchase_order_pdf("Synthetic Company", markup, VENDOR)).split())
        self.assertIn("<b>bold</b> markup", marked)
        self.assertIn("not set", text)

    def test_no_lines_falls_back_to_order_total(self):
        po = dict(PO, lines=[], total="42.00", note="")
        text = " ".join(text_of(purchase_order_pdf("", po, VENDOR)).split())
        self.assertIn("42.00", text)
        self.assertNotIn("Note:", text)


if __name__ == "__main__":
    unittest.main()
