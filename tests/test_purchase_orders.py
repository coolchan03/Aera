import unittest
from decimal import Decimal

from aera.documents import Bill, DocumentError, PurchaseOrder, convert_po_to_bill


class PurchaseOrderTests(unittest.TestCase):
    def test_purchase_order_never_posts(self):
        po = PurchaseOrder("PO-1", "v-1", Decimal("300.00"))
        self.assertFalse(po.posts_to_ledger)
        self.assertEqual(po.status, "draft")

    def test_conversion_requires_approval(self):
        po = PurchaseOrder("PO-1", "v-1", Decimal("300.00"))
        with self.assertRaises(DocumentError):
            convert_po_to_bill(po, "BILL-1", approved=False)

    def test_approved_conversion_creates_open_bill_with_link(self):
        po = PurchaseOrder("PO-1", "v-1", Decimal("300.00"))
        result = convert_po_to_bill(po, "BILL-1", approved=True)
        self.assertEqual(result.bill, Bill("BILL-1", "v-1", Decimal("300.00")))
        self.assertEqual(result.source_document_id, "PO-1")
        self.assertEqual(result.purchase_order.status, "converted")

    def test_po_converts_only_once(self):
        po = PurchaseOrder("PO-1", "v-1", Decimal("300.00"), status="converted")
        with self.assertRaises(DocumentError):
            convert_po_to_bill(po, "BILL-2", approved=True)

    def test_non_positive_total_rejected(self):
        with self.assertRaises(DocumentError):
            PurchaseOrder("PO-1", "v-1", Decimal("0"))
