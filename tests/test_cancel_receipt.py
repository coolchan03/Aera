"""A sales receipt can be cancelled in one step, and the money leaves the account it went into."""
import unittest
from decimal import Decimal as D

import test_sales_and_statements as base
from aera.ui import entry_service, sales, services


class Tests(unittest.TestCase):
    setUp = base.Tests.setUp

    def totals(self):
        out = {}
        for p in entry_service.saved_postings(self.ws):
            for account, value in p["splits"]:
                out[account] = out.get(account, D("0")) + D(value)
        return {a: v for a, v in out.items() if v}

    def test_cancel(self):
        banks = [n for _i, n, t in self.accounts if t in ("BANK", "CASH", "ASSET")]
        income = next(n for _i, n, t in self.accounts if t == "INCOME")
        tax = next(n for _i, n, t in self.accounts if t == "LIABILITY")
        for deposit in banks[:2]:
            services.save_party(self.ws, {"kind": "customer", "name": "Walk in " + deposit})
            number, total = sales.record_receipt(
                self.ws, ["Walk in " + deposit, "2026-03-02", deposit, "10", tax],
                [["Widget", income, "2", "50.00", ""]])
            self.assertEqual(total, D("110.00"))
            with self.assertRaisesRegex(ValueError, "before the receipt"):
                sales.cancel_receipt(self.ws, number, "2026-03-01")
            self.assertEqual(sales.cancel_receipt(self.ws, number, "2026-03-03"), (number, total))
            self.assertEqual(self.totals(), {})
            for kind in ("cash_basis_profit_and_loss", "profit_and_loss"):
                report = services.run_report(self.ws, kind, "2026-01-01", "2026-12-31")
                self.assertEqual([r[-1] for r in report.rows if r and r[0] == "Net income"], ["0.00"], kind)
            with self.assertRaisesRegex(ValueError, "already"):
                sales.cancel_receipt(self.ws, number, "2026-03-04")


if __name__ == "__main__":
    unittest.main()
