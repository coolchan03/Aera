import csv
import io
import unittest
from decimal import Decimal as D

from aera.reports import Split, profit_and_loss
from aera.export import profit_and_loss_rows, to_csv, to_html

TYPES = {"Checking": "ASSET", "Income": 'INCOME', "Fees, \"special\" <b>": "EXPENSE"}


def report():
    s = [Split("s1", "t1", "2026-01-05", "Checking", D("500.00")),
         Split("s2", "t1", "2026-01-05", "Income", D("-500.00")),
         Split("s3", "t2", "2026-01-06", 'Fees, "special" <b>', D("3.10")),
         Split("s4", "t2", "2026-01-06", "Checking", D("-3.10"))]
    return profit_and_loss(s, TYPES, "2026-01-01", "2026-01-31", 6)


class ExportTests(unittest.TestCase):
    def test_rows_hold_labels_exact_amounts_and_net_income(self):
        rows = profit_and_loss_rows(report())
        self.assertIn(["Income", "Income", "500.00"], rows)
        self.assertEqual(rows[-1], ["Net income", "", "496.90"])

    def test_csv_round_trips_commas_quotes_and_unicode(self):
        text = to_csv(profit_and_loss_rows(report()))
        parsed = list(csv.reader(io.StringIO(text)))
        self.assertIn(["Expense", 'Fees, "special" <b>', "3.10"], parsed)

    def test_csv_values_match_the_report_figures(self):
        parsed = list(csv.reader(io.StringIO(to_csv(profit_and_loss_rows(report())))))
        self.assertEqual(parsed[-1][2], "496.90")

    def test_html_escapes_source_text(self):
        html = to_html(profit_and_loss_rows(report()), title="P&L <test>")
        self.assertNotIn("<b>", html)
        self.assertIn("&lt;b&gt;", html)
        self.assertIn("P&amp;L &lt;test&gt;", html)

    def test_html_contains_the_exact_totals(self):
        self.assertIn("496.90", to_html(profit_and_loss_rows(report()), title="x"))


if __name__ == "__main__":
    unittest.main()
