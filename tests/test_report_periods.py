import unittest
from datetime import date

from aera.ui.services import period_range


class Tests(unittest.TestCase):
    def test_calendar_year(self):
        day = date(2027, 1, 15)
        self.assertEqual(period_range("this_month", day), ("2027-01-01", "2027-01-31"))
        self.assertEqual(period_range("last_month", day), ("2026-12-01", "2026-12-31"))
        self.assertEqual(period_range("last_quarter", day), ("2026-10-01", "2026-12-31"))
        self.assertEqual(period_range("this_year_to_date", day), ("2027-01-01", "2027-01-15"))
        self.assertEqual(period_range("this_year", day), ("2027-01-01", "2027-12-31"))
        self.assertEqual(period_range("last_year", day), ("2026-01-01", "2026-12-31"))

    def test_fiscal_year_from_july(self):
        day = date(2027, 2, 28)
        self.assertEqual(period_range("this_quarter", day, 7), ("2027-01-01", "2027-03-31"))
        self.assertEqual(period_range("this_year", day, 7), ("2026-07-01", "2027-06-30"))
        self.assertEqual(period_range("last_year", day, 7), ("2025-07-01", "2026-06-30"))
        self.assertEqual(period_range("this_quarter", date(2027, 6, 30), 5), ("2027-05-01", "2027-07-31"))
        with self.assertRaises(ValueError):
            period_range("someday", day)


if __name__ == "__main__":
    unittest.main()
