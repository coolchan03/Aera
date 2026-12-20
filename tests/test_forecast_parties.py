"""M12 per-party forecasts, customer profitability (cost unavailable) and vendor spending."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera import party_book
from aera.company import CompanyService
from aera.forecast_report import (customer_profitability, customer_profitability_csv, forecast_by_party,
                                  forecast_by_party_csv, vendor_spending, vendor_spending_csv)
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine


class PartyReportTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "synthetic.aera"
        CompanyService(DemoEngine()).create(path, name="Synthetic Parties")
        self.store = CompanyStore(path)
        self.a = party_book.save_party(self.store, {"kind": "customer", "name": "Alpha €"})
        self.b = party_book.save_party(self.store, {"kind": "customer", "name": "Beta"})
        self.v = party_book.save_party(self.store, {"kind": "vendor", "name": "Vendor One"})

    def test_per_party_forecast_separates_customers_and_vendors(self):
        party_book.create_document(self.store, "AR", self.a["id"], "100.00", "2026-01-05")
        party_book.create_document(self.store, "AR", self.a["id"], "200.00", "2026-02-05")
        party_book.create_document(self.store, "AR", self.b["id"], "90.00", "2026-01-10")
        party_book.create_document(self.store, "AP", self.v["id"], "500.00", "2026-01-11")
        result = forecast_by_party(self.store, "AR", 3, 2, "2026-03-31")
        self.assertEqual([p["party_name"] for p in result["parties"]], ["Alpha €", "Beta"])
        alpha, beta = result["parties"]
        self.assertEqual(alpha["monthly_forecast"], D("100.00"))
        self.assertEqual(alpha["forecast_total"], D("200.00"))
        self.assertEqual([r["month"] for r in alpha["forecast_rows"]], ["2026-04", "2026-05"])
        self.assertEqual(beta["monthly_forecast"], D("30.00"))
        vendors = forecast_by_party(self.store, "AP", 3, 1, "2026-03-31")
        self.assertEqual([p["party_name"] for p in vendors["parties"]], ["Vendor One"])
        self.assertEqual(vendors["parties"][0]["monthly_forecast"], D("166.67"))
        text = forecast_by_party_csv(result)
        self.assertEqual(text.splitlines()[0], "Party,Section,Month,Amount")
        self.assertIn("Alpha €,History,2026-01,100.00", text)
        self.assertIn("Alpha €,Forecast,2026-04,100.00", text)

    def test_no_documents_in_window_gives_no_party_rows(self):
        party_book.create_document(self.store, "AR", self.a["id"], "100.00", "2025-01-05")
        result = forecast_by_party(self.store, "AR", 2, 1, "2026-03-31")
        self.assertEqual(result["parties"], [])

    def test_customer_profitability_shows_revenue_and_marks_cost_unavailable(self):
        party_book.create_document(self.store, "AR", self.a["id"], "100.00", "2026-01-05")
        party_book.create_document(self.store, "AR", self.a["id"], "50.00", "2026-02-05")
        party_book.record_credit(self.store, "INV-0001", "10.00", "2026-02-10")
        result = customer_profitability(self.store)
        self.assertFalse(result["cost_available"])
        self.assertTrue(any("Cost of sales is not stored" in line for line in result["limits"]))
        row = next(r for r in result["rows"] if r["party_name"] == "Alpha €")
        self.assertEqual(row["revenue"], D("150.00"))
        self.assertEqual(row["credits"], D("10.00"))
        self.assertEqual(row["net_invoiced"], D("140.00"))
        self.assertIsNone(row["cost"])
        self.assertIsNone(row["gross_profit"])
        self.assertIsNone(row["margin"])
        self.assertTrue(row["cost_status"].startswith("unavailable"))
        text = customer_profitability_csv(result)
        parsed = list(__import__("csv").reader(__import__("io").StringIO(text)))
        alpha = next(r for r in parsed if r[0] == "Alpha €")
        self.assertEqual((alpha[1], alpha[4], alpha[5], alpha[8]), ("150.00", "140.00", "", "unavailable: cost data is not saved"))

    def test_vendor_spending_and_csv(self):
        party_book.create_document(self.store, "AP", self.v["id"], "80.00", "2026-01-01")
        party_book.create_document(self.store, "AP", self.v["id"], "20.00", "2026-02-01")
        result = vendor_spending(self.store)
        self.assertEqual(result["rows"][0]["net_invoiced"], D("100.00"))
        self.assertEqual(result["rows"][0]["documents"], 2)
        self.assertIn("Vendor One,100.00", vendor_spending_csv(result))


if __name__ == "__main__":
    unittest.main()
