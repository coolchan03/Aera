from datetime import date, timedelta
from fractions import Fraction
import unittest

from aera.recurring import find_recurring, is_missed, label_lines
from aera.rules import BankLine


def bank(line_id, on, description, amount, **extra):
    return BankLine(line_id, on, description, Fraction(amount), **extra)


def monthly(prefix, description, amount, days, start_month=1, year=2026):
    return [bank(f"{prefix}{i}", date(year, start_month + i, day), description, amount)
            for i, day in enumerate(days)]


class RecurringTests(unittest.TestCase):
    def test_monthly_subscription(self):
        lines = monthly("n", "ACH NETFLIX.COM", "-15.49", [3, 3, 4, 3, 5])
        [series] = find_recurring(lines)
        self.assertEqual((series.cadence, series.label), ("monthly", "Recurring monthly"))
        self.assertEqual(series.line_ids, ("n0", "n1", "n2", "n3", "n4"))
        self.assertEqual(series.typical_amount, Fraction("-15.49"))
        self.assertFalse(series.amount_varies)
        self.assertEqual(series.last_seen, date(2026, 5, 5))
        self.assertEqual(series.next_expected, date(2026, 6, 3))
        self.assertEqual(series.as_dict()["typical_amount"], "-15.49")

    def test_end_of_month_dates_are_monthly(self):
        lines = [bank("r1", date(2026, 1, 31), "ONLINE TRANSFER RENT", "-1850.00"),
                 bank("r2", date(2026, 2, 28), "ONLINE TRANSFER RENT", "-1850.00"),
                 bank("r3", date(2026, 3, 31), "ONLINE TRANSFER RENT", "-1850.00"),
                 bank("r4", date(2026, 4, 30), "ONLINE TRANSFER RENT", "-1850.00")]
        [series] = find_recurring(lines)
        self.assertEqual(series.cadence, "monthly")
        self.assertEqual(series.next_expected, date(2026, 5, 31))

    def test_varying_amount_within_tolerance(self):
        lines = monthly("u", "AUSTIN ENERGY UTIL PMT", "-100.00", [12, 12, 13, 12])
        lines[1] = bank("u1", lines[1].on, lines[1].description, "-103.20")
        lines[2] = bank("u2", lines[2].on, lines[2].description, "-97.85")
        [series] = find_recurring(lines)
        self.assertTrue(series.amount_varies)
        self.assertEqual(len(series.line_ids), 4)
        self.assertEqual(find_recurring(lines, amount_tolerance=Fraction(1, 100)), [])

    def test_weekly(self):
        start = date(2026, 2, 6)
        lines = [bank(f"w{i}", start + timedelta(days=7 * i + (1 if i == 2 else 0)),
                      "POS DEBIT HEB #0412 AUSTIN TX", "-60.00") for i in range(6)]
        [series] = find_recurring(lines)
        self.assertEqual(series.cadence, "weekly")
        self.assertEqual(len(series.line_ids), 6)
        self.assertEqual(series.next_expected, lines[-1].on + timedelta(days=7))

    def test_biweekly_payroll(self):
        start = date(2026, 1, 9)
        lines = [bank(f"p{i}", start + timedelta(days=14 * i), "ACH DEPOSIT ACME CORP PAYROLL", "2450.00")
                 for i in range(5)]
        [series] = find_recurring(lines)
        self.assertEqual((series.cadence, series.direction), ("biweekly", "in"))

    def test_semimonthly(self):
        days = [date(2026, 1, 1), date(2026, 1, 15), date(2026, 2, 2), date(2026, 2, 16),
                date(2026, 3, 2), date(2026, 3, 16)]
        lines = [bank(f"s{i}", d, "GUSTO PAYROLL", "3000.00") for i, d in enumerate(days)]
        [series] = find_recurring(lines)
        self.assertEqual(series.cadence, "semimonthly")
        # The first pay date usually lands on the 2nd here, so that is expected next.
        self.assertEqual(series.next_expected, date(2026, 4, 2))

    def test_annual(self):
        lines = [bank("a1", date(2023, 8, 14), "ADOBE *ANNUAL PLAN", "-239.88"),
                 bank("a2", date(2024, 8, 14), "ADOBE *ANNUAL PLAN", "-239.88"),
                 bank("a3", date(2025, 8, 15), "ADOBE *ANNUAL PLAN", "-239.88")]
        [series] = find_recurring(lines)
        self.assertEqual(series.cadence, "annual")
        self.assertEqual(series.next_expected, date(2026, 8, 14))

    def test_quarterly_and_uneven_quarters(self):
        premium = [bank(f"q{i}", d, "STATE FARM INSURANCE PREMIUM", "-310.00") for i, d in
                   enumerate([date(2026, 1, 10), date(2026, 4, 10), date(2026, 7, 11), date(2026, 10, 10)])]
        [series] = find_recurring(premium)
        self.assertEqual((series.cadence, series.next_expected), ("quarterly", date(2027, 1, 10)))
        estimates = [bank(f"e{i}", d, "IRS USATAXPYMT", "-2500.00") for i, d in
                     enumerate([date(2026, 1, 15), date(2026, 4, 15), date(2026, 6, 16), date(2026, 9, 15)])]
        self.assertEqual(find_recurring(estimates), [])

    def test_irregular_lines_are_not_recurring(self):
        days = [date(2026, 1, 3), date(2026, 1, 4), date(2026, 1, 19), date(2026, 2, 27),
                date(2026, 3, 2), date(2026, 4, 21)]
        coffee = [bank(f"c{i}", d, f"POS DEBIT STARBUCKS #1234 AUSTIN TX {d.month}/{d.day}", "-5.75")
                  for i, d in enumerate(days)]
        varied = monthly("v", "CHECKCARD HOME DEPOT #0581", "-10.00", [5, 5, 5, 5])
        varied = [bank(l.line_id, l.on, l.description, a) for l, a in zip(varied, ["-10", "-85", "-240", "-33"])]
        self.assertEqual(find_recurring(coffee + varied), [])

    def test_too_few_occurrences(self):
        lines = monthly("n", "ACH NETFLIX.COM", "-15.49", [3, 3])
        self.assertEqual(find_recurring(lines), [])
        self.assertEqual(len(find_recurring(lines, min_occurrences=2)), 1)

    def test_one_offs_at_the_same_vendor_are_left_out(self):
        prime = monthly("p", "AMAZON PRIME*2K3LM0 AMZN.COM/BILL WA", "-14.99", [8, 8, 8, 8])
        extra = [bank("x1", date(2026, 2, 20), "AMAZON PRIME*7HH2Q AMZN.COM/BILL WA", "-14.99"),
                 bank("x2", date(2026, 3, 1), "AMAZON PRIME*91JQ0 AMZN.COM/BILL WA", "-129.00")]
        [series] = find_recurring(prime + extra)
        self.assertEqual(series.line_ids, ("p0", "p1", "p2", "p3"))
        labels = label_lines(prime + extra, [series])
        self.assertEqual(labels, {f"p{i}": "Recurring monthly" for i in range(4)})

    def test_each_line_in_one_series_and_ids_are_stable(self):
        lines = (monthly("n", "ACH NETFLIX.COM", "-15.49", [3, 3, 3, 3])
                 + monthly("s", "SPOTIFY USA XXXX4821", "-11.99", [20, 20, 20, 20]))
        series = find_recurring(lines)
        self.assertEqual(len(series), 2)
        ids = [i for s in series for i in s.line_ids]
        self.assertEqual(len(ids), len(set(ids)))
        again = find_recurring(list(reversed(lines)))
        self.assertEqual([s.series_id for s in series], [s.series_id for s in again])

    def test_missed_series(self):
        lines = monthly("n", "ACH NETFLIX.COM", "-15.49", [3, 3, 3])
        [on_time] = find_recurring(lines, today=date(2026, 4, 6))
        [late] = find_recurring(lines, today=date(2026, 4, 10))
        self.assertFalse(on_time.missed)
        self.assertTrue(late.missed)
        self.assertTrue(is_missed(on_time, date(2026, 5, 1)))

    def test_bad_arguments(self):
        lines = monthly("n", "ACH NETFLIX.COM", "-15.49", [3, 3, 3])
        for kwargs in ({"min_occurrences": 1}, {"amount_tolerance": 0.05}, {"amount_tolerance": Fraction(3, 2)},
                       {"today": "2026-04-01"}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                find_recurring(lines, **kwargs)
        with self.assertRaises(ValueError):
            find_recurring(lines + lines[:1])


if __name__ == "__main__":
    unittest.main()
