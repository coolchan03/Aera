"""Money refunded out of the holding account is no longer offered for deposit."""
import unittest
from decimal import Decimal as D

import test_sales_and_statements as base
from aera.ui import sales, services


class Tests(unittest.TestCase):
    setUp = base.Tests.setUp

    def test_cancelled_receipt_is_not_waiting(self):
        from aera.ui.worksheet_logic import DepositsSheet
        holding = next(n for _i, n, t in self.accounts if t in ("CASH", "ASSET", "BANK"))
        income = next(n for _i, n, t in self.accounts if t == "INCOME")
        services.save_party(self.ws, {"kind": "customer", "name": "W"})
        numbers = [sales.record_receipt(self.ws, ["W", "2026-03-02", holding, "", ""],
                                        [["Widget", income, "1", price, ""]])[0] for price in ("50.00", "70.00")]
        sheet = DepositsSheet.__new__(DepositsSheet)
        sheet.workspace = self.ws
        amounts = lambda: sorted(a for _d, _t, a in sheet._waiting(holding).values())
        self.assertEqual(amounts(), [D("50"), D("70")])
        sales.cancel_receipt(self.ws, numbers[0], "2026-03-03")
        self.assertEqual(amounts(), [D("70")])


if __name__ == "__main__":
    unittest.main()
