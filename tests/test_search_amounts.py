"""Find an amount however it is typed, and refuse fractions of a cent when paying."""
import unittest

import test_sales_and_statements as base
from aera.ui import sales, services


class Tests(unittest.TestCase):
    setUp = base.Tests.setUp

    def test_amounts(self):
        saved = services.save_party(self.ws, {"kind": "vendor", "name": "V"})
        party = saved["id"] if isinstance(saved, dict) else saved
        bill = services.create_document(self.ws, "AP", party, "1200.00", "2026-03-01")
        services.post_document(self.ws, bill)
        for typed in ("1200", "1,200", "$1,200", "1,200.00"):
            self.assertTrue(any(row[0] == "Bill" for row in sales.search(self.ws, typed)), typed)
        self.assertFalse(any(row[0] == "Bill" for row in sales.search(self.ws, "$1,201")))
        bank = next(n for _i, n, t in self.accounts if t == "BANK")
        with self.assertRaisesRegex(ValueError, "fraction of a cent"):
            sales.pay_bills(self.ws, [(bill, "10.005")], "2026-03-02", bank)


if __name__ == "__main__":
    unittest.main()
