import unittest
from datetime import date
from types import MappingProxyType

from aera.planning import PlanningBook, PlanningError


class PlanningTests(unittest.TestCase):
    def test_customer_profitability_is_source_backed_and_exact(self):
        book = PlanningBook()
        book.add("r1", "customer-1", "customer_revenue", "125.50", date(2026, 1, 1), "source-1")
        book.add("c1", "customer-1", "customer_cost", "25.25", date(2026, 1, 2), "source-2")
        book.add("r2", "customer-2", "customer_revenue", "50.00", date(2025, 12, 31), "source-3")
        self.assertEqual(book.entries[0].source_id, "source-2")
        result = book.customer_profitability(date(2026, 1, 1), date(2026, 1, 31))
        self.assertEqual(result["customer-1"]["profit"], "100.25")
        self.assertEqual(result["customer-1"]["source_ids"], ("source-1", "source-2"))
        self.assertIsInstance(result, MappingProxyType)
        with self.assertRaises(TypeError):
            result["customer-1"]["profit"] = "tampered"

    def test_vendor_forecast_annualizes_spend_to_period_end(self):
        book = PlanningBook()
        book.add("v1", "vendor-1", " vendor_spend ", "50.00", date(2026, 1, 1), "source-1")
        book.add("v2", "vendor-1", "vendor_spend", "25.00", date(2026, 1, 5), "source-2")
        forecast = book.vendor_spending_forecast(date(2026, 1, 1), date(2026, 1, 10), date(2026, 1, 5))
        self.assertEqual(forecast["vendor-1"]["projected_spend"], "150.00")
        self.assertEqual(forecast["vendor-1"]["source_ids"], ("source-1", "source-2"))

    def test_duplicate_source_and_invalid_forecast_fail_closed(self):
        book = PlanningBook()
        book.add("v1", "vendor-1", "vendor_spend", "10.00", date(2026, 1, 1), "source-1")
        with self.assertRaises(PlanningError):
            book.add("v2", "vendor-2", "vendor_spend", "10.00", date(2026, 1, 2), "source-1")
        with self.assertRaises(PlanningError):
            book.vendor_spending_forecast(date(2026, 1, 1), date(2026, 1, 10), date(2025, 12, 31))

    def test_benchmarks_retain_source_date_unit_and_comparability_limits(self):
        book = PlanningBook()
        benchmark = book.add_benchmark("b1", "gross-margin", "42.5", "industry-report",
                                       date(2026, 3, 1), "%", "different fiscal years")
        self.assertEqual(benchmark.value, "42.5")
        self.assertEqual(book.benchmarks(metric="gross-margin")[0].comparability_limits,
                         "different fiscal years")
        with self.assertRaises(PlanningError):
            book.add_benchmark("b1", "gross-margin", "43", "other", date(2026, 4, 1), "%", "limits")
        with self.assertRaises(PlanningError):
            book.add_benchmark("b2", "net-margin", "20", "industry-report", date(2026, 4, 1), "%", "limits")


if __name__ == "__main__":
    unittest.main()
