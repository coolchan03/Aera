import unittest
from decimal import Decimal as D

from aera.documents import Estimate, convert_to_invoice, DocumentError


def est(total="250.00"):
    return Estimate(document_id="EST-1", party_id="C1", total=D(total))


class NonpostingTests(unittest.TestCase):
    def test_estimate_never_posts(self):
        self.assertFalse(est().posts_to_ledger)

    def test_conversion_requires_explicit_approval(self):
        with self.assertRaises(DocumentError):
            convert_to_invoice(est(), invoice_id="INV-1", approved=False)

    def test_approved_conversion_produces_open_invoice_with_source_link(self):
        converted = convert_to_invoice(est(), invoice_id="INV-1", approved=True)
        self.assertEqual(converted.invoice.total, D("250.00"))
        self.assertEqual(converted.invoice.status, "open")
        self.assertEqual(converted.source_document_id, "EST-1")
        self.assertEqual(converted.estimate.status, "converted")

    def test_already_converted_estimate_cannot_convert_again(self):
        once = convert_to_invoice(est(), "INV-1", approved=True).estimate
        with self.assertRaises(DocumentError):
            convert_to_invoice(once, "INV-2", approved=True)

    def test_non_positive_total_is_rejected(self):
        with self.assertRaises(DocumentError):
            Estimate("EST-2", "C1", D("0"))


if __name__ == "__main__":
    unittest.main()
