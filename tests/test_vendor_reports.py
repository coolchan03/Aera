"""1099 and W-9 tracking, and the positive pay list."""
import unittest

import test_daily_tasks as daily
import test_sales_and_statements as base
from aera.ui import services
from aera.ui.worksheet_logic import PayBillsSheet


class Tests(unittest.TestCase):
    setUp = base.Tests.setUp
    account, document = daily.Tests.account, daily.Tests.document

    def test_paid_amounts_and_missing_w9(self):
        bill = self.document("AP", "900.00", "2026-01-15")
        bank = next(n for _i, n, t in self.accounts if t == "BANK")
        PayBillsSheet(self.ws).pay({"payment": [["2026-02-01", bank]], "bills": [[bill, ""]]})
        report = lambda: services.run_report(self.ws, "vendors_1099", "2026-01-01", "2026-12-31")
        self.assertEqual(report().state, "no data")
        vendor = next(p for p in services.list_parties(self.ws) if p["kind"] == "vendor")
        services.save_party(self.ws, {**vendor, "form_1099": "Yes"}, vendor["id"])
        self.assertEqual(report().rows[1], ("Supplier", "MISSING", "900.00"))
        with self.assertRaises(ValueError):
            services.save_party(self.ws, {**vendor, "w9_received": "soon"}, vendor["id"])
        self.assertEqual(services.run_report(self.ws, "positive_pay", "2026-01-01", "2026-12-31").state, "no data")


if __name__ == "__main__":
    unittest.main()
