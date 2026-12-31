"""Months without an invoice count as zero in a forecast's history."""
import unittest
from datetime import date
from decimal import Decimal as D

import test_sales_and_statements as base
from aera.ui import book_links, services


class Tests(unittest.TestCase):
    setUp = base.Tests.setUp

    def test_quiet_months_are_listed_as_zero(self):
        services.save_party(self.ws, {"kind": "customer", "name": "Once A Year"})
        customer = next(p for p in services.list_parties(self.ws) if p["name"] == "Once A Year")
        services.create_document(self.ws, "AR", customer["id"], "1200.00", "2025-11-10")
        rows = [r for r in book_links.monthly_history(self.ws, today=date(2026, 3, 15)) if r[0] == "Once A Year"]
        self.assertEqual([r[1] for r in rows], ["2025-11", "2025-12", "2026-01", "2026-02"])
        self.assertEqual([r[2] for r in rows], [D("1200.00"), D("0"), D("0"), D("0")])


if __name__ == "__main__":
    unittest.main()
