"""Aging on a past date ignores credit notes and refunds made after it."""
import unittest

import test_sales_and_statements as base
from aera.ui import services


class Tests(unittest.TestCase):
    setUp = base.Tests.setUp

    def open_total(self, as_of):
        rows = services.run_report(self.ws, "open_invoices", "2026-01-01", as_of).rows
        aging = services.run_report(self.ws, "ar_aging", "2026-01-01", as_of).rows
        self.assertEqual(rows[-1][-1], aging[-1][-1], as_of)
        return rows[-1][-1]

    def test_later_credit_and_refund(self):
        saved = services.save_party(self.ws, {"kind": "customer", "name": "A"})
        party = saved["id"] if isinstance(saved, dict) else saved
        invoice = services.create_document(self.ws, "AR", party, "100.00", "2026-11-01")
        services.post_document(self.ws, invoice)
        services.credit_document(self.ws, invoice, "40.00", "2027-01-05")
        self.assertEqual((self.open_total("2026-12-31"), self.open_total("2027-01-31")), ("100.00", "60.00"))
        services.record_payment_as(self.ws, invoice, "60.00", "2026-12-01", "PAY-1")
        services.post_payment(self.ws, invoice, "PAY-1")
        services.refund_document(self.ws, invoice, "PAY-1", "25.00", "2027-01-10")
        self.assertEqual((self.open_total("2026-12-31"), self.open_total("2027-01-31")), ("40.00", "25.00"))


if __name__ == "__main__":
    unittest.main()
