import unittest
from decimal import Decimal as D

from aera.periods import monthly_periods, quarterly_periods, Period, PeriodError
from aera.reports import Split, period_profit_and_loss, ReportError

TYPES = {"Checking": "ASSET", "Income": "INCOME"}


def splits():
    out = []
    for n, (date, amount) in enumerate((("2026-01-15", "10.00"), ("2026-02-10", "20.00"), ("2026-04-02", "40.00"),
                                         ("2026-12-31", "80.00"), ("2027-01-01", "160.00")), start=1):
        out.append(Split(f"i{n}", f"t{n}", date, "Income", -D(amount)))
        out.append(Split(f"c{n}", f"t{n}", date, "Checking", D(amount)))
    return out


class PeriodGeneratorTests(unittest.TestCase):
    def test_monthly_periods_cover_a_calendar_year(self):
        p = monthly_periods(2026)
        self.assertEqual(len(p), 12)
        self.assertEqual((p[0].start, p[0].end, p[1].start, p[1].end), ("2026-01-01", "2026-01-31", "2026-02-01", "2026-02-28"))
        self.assertEqual(p[-1].end, "2026-12-31")

    def test_february_in_a_leap_year_has_29_days(self):
        self.assertEqual(monthly_periods(2028)[1].end, "2028-02-29")

    def test_calendar_quarters(self):
        q = quarterly_periods(2026)
        self.assertEqual([(x.label, x.start, x.end) for x in q],
                         [("Q1 2026", "2026-01-01", "2026-03-31"), ("Q2 2026", "2026-04-01", "2026-06-30"),
                          ("Q3 2026", "2026-07-01", "2026-09-30"), ("Q4 2026", "2026-10-01", "2026-12-31")])

    def test_fiscal_year_starting_in_april_labels_by_fiscal_year_and_spans_calendar_years(self):
        q = quarterly_periods(2026, fiscal_start_month=4)
        self.assertEqual((q[0].start, q[0].end), ("2026-04-01", "2026-06-30"))
        self.assertEqual((q[3].start, q[3].end), ("2027-01-01", "2027-03-31"))
        self.assertEqual(q[0].label, "FY2026 Q1")

    def test_bad_inputs_are_rejected(self):
        for bad in (0, 13):
            with self.assertRaises(PeriodError):
                monthly_periods(2026, fiscal_start_month=bad)
        with self.assertRaises(PeriodError):
            quarterly_periods(1800)

    def test_custom_period_validates_order_and_label(self):
        with self.assertRaises(PeriodError):
            Period("x", "2026-02-01", "2026-01-01")
        with self.assertRaises(PeriodError):
            Period("", "2026-01-01", "2026-01-31")


class PeriodReportTests(unittest.TestCase):
    def test_each_period_column_has_its_own_net_income(self):
        cols = period_profit_and_loss(splits(), TYPES, quarterly_periods(2026), source_revision=3)
        self.assertEqual([c.report.net_income for c in cols.columns], [D("30.00"), D("40.00"), D("0"), D("80.00")])

    def test_columns_are_in_the_requested_order_and_labelled(self):
        cols = period_profit_and_loss(splits(), TYPES, quarterly_periods(2026), 3)
        self.assertEqual([c.period.label for c in cols.columns], ["Q1 2026", "Q2 2026", "Q3 2026", "Q4 2026"])

    def test_custom_overlapping_periods_are_allowed_for_ytd_comparisons(self):
        periods = [Period("Month", "2026-02-01", "2026-02-28"), Period("YTD", "2026-01-01", "2026-02-28")]
        cols = period_profit_and_loss(splits(), TYPES, periods, 3)
        self.assertEqual([c.report.net_income for c in cols.columns], [D("20.00"), D("30.00")])

    def test_duplicate_labels_and_empty_lists_are_rejected(self):
        with self.assertRaises(ReportError):
            period_profit_and_loss(splits(), TYPES, [], 3)
        dup = [Period("A", "2026-01-01", "2026-01-31"), Period("A", "2026-02-01", "2026-02-28")]
        with self.assertRaises(ReportError):
            period_profit_and_loss(splits(), TYPES, dup, 3)

    def test_monthly_columns_sum_to_the_whole_year(self):
        cols = period_profit_and_loss(splits(), TYPES, monthly_periods(2026), 3)
        self.assertEqual(sum((c.report.net_income for c in cols.columns), D("0")), D("150.00"))


if __name__ == "__main__":
    unittest.main()
