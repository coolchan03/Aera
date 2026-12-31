"""Nothing may stay stuck in 2026 once 2027 starts."""
import unittest
from datetime import date

from aera.ui import services


class Tests(unittest.TestCase):
    def test_estimate_works_for_both_years_and_defaults_follow_the_date(self):
        for year in (2026, 2027):
            lines = services.tax_estimate(year, "200000")["lines"]
            self.assertEqual([line["key"] for line in lines], ["ss_employer", "medicare_employer", "futa"])
            self.assertTrue(all(line["sources"] for line in lines))
        self.assertEqual(services.tax_estimate(2027, "200000")["lines"][0]["taxable_wages"], 192300)
        self.assertEqual(services.default_tax_year(date(2027, 1, 1)), 2027)
        self.assertEqual(services.default_tax_year(date(2031, 1, 1)), 2027)
        self.assertEqual(services.last_completed_quarter(date(2027, 1, 15)), (2026, 4))
        self.assertEqual(services.last_completed_quarter(date(2027, 5, 1)), (2027, 1))


if __name__ == "__main__":
    unittest.main()
