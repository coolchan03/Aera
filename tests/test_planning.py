import unittest
from datetime import date

from aera.planning import PlanningBook, PlanningError


class PlanningTests(unittest.TestCase):
    def test_customer_profitability_is_source_backed_and_exact(self):
        book = PlanningBook()
        book.add("r1", "customer-1", "customer_revenue", "125.50", date(2026, 1, 1), "source-1")
        book.add("c1", "customer-1", "customer_cost", "25.25", date(2026, 1, 2), "source-2")
        book.add("r2", "customer-2", "customer_revenue", "50.00", date(2025, 12, 31), "source-3")
        self.assertEqual(book.customer_profitability(date(2026, 1, 1), date(2026, 1, 31)),
                         {"customer-1": {"revenue": "125.50", "cost": "25.25", "profit": "100.25"}})

    def test_vendor_forecast_annualizes_spend_to_period_end(self):
        book = PlanningBook()
        book.add("v1", "vendor-1", "vendor_spend", "50.00", date(2026, 1, 1), "source-1")
        book.add("v2", "vendor-1", "vendor_spend", "25.00", date(2026, 1, 5), "source-2")
        forecast = book.vendor_spending_forecast(date(2026, 1, 1), date(2026, 1, 10), date(2026, 1, 5))
        self.assertEqual(forecast["vendor-1"], {"spend_to_date": "75.00", "projected_spend": "150.00"})

    def test_duplicate_source_and_invalid_forecast_fail_closed(self):
        book = PlanningBook()
        book.add("v1", "vendor-1", "vendor_spend", "10.00", date(2026, 1, 1), "source-1")
        with self.assertRaises(PlanningError):
            book.add("v2", "vendor-2", "vendor_spend", "10.00", date(2026, 1, 2), "source-1")
        with self.assertRaises(PlanningError):
            book.vendor_spending_forecast(date(2026, 1, 1), date(2026, 1, 10), date(2025, 12, 31))


if __name__ == "__main__":
    unittest.main()
