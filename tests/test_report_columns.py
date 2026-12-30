"""Comparison columns: one column per year, quarter or month, following the company fiscal year."""
import io
import unittest

from aera.ui.report_view import build_report, export_report

TYPES = {"bank": "BANK", "sales": "INCOME", "rent": "EXPENSE", "other": "INCOME", "equity": "EQUITY"}
NAMES = {"bank": "Bank", "sales": "Sales", "rent": "Rent", "other": "Sales"}  # two accounts share a name


def entry(n, day, debit, credit, value):
    return {"command_id": f"c{n}", "posted_on": day, "splits": [(debit, value), (credit, "-" + value)]}


POSTINGS = [
    entry(1, "2023-03-10", "bank", "sales", "100.00"),
    entry(2, "2024-05-02", "bank", "sales", "200.00"),
    entry(3, "2024-08-20", "rent", "bank", "30.00"),
    entry(4, "2024-11-01", "bank", "other", "5.00"),
]


def run(kind, columns, start="2023-01-01", end="2024-12-31", **kwargs):
    return build_report(kind, POSTINGS, start=start, end=end, types=TYPES, names=NAMES, demo=False,
                        cash_accounts=("bank",), columns=columns, **kwargs)


class YearColumnTests(unittest.TestCase):
    def test_profit_and_loss_has_one_column_per_year_and_a_total(self):
        result = run("profit_and_loss", "year")
        self.assertEqual(result.rows, (
            ("Section", "Account", "2023", "2024", "Total"),
            ("Income", "Sales", "0.00", "5.00", "5.00"),       # "other"
            ("Income", "Sales", "100.00", "200.00", "300.00"),  # "sales"
            ("Total income", "", "100.00", "205.00", "305.00"),
            ("Expense", "Rent", "0.00", "30.00", "30.00"),
            ("Total expenses", "", "0.00", "30.00", "30.00"),
            ("Net income", "", "100.00", "175.00", "275.00")))
        self.assertEqual(result.amount_columns, 3)
        self.assertIn("by year", result.title)

    def test_balance_sheet_columns_are_balances_at_each_period_end_without_a_total(self):
        result = run("balance_sheet", "year")
        self.assertEqual(result.rows[0], ("Section", "Account", "2023", "2024"))
        self.assertIn(("Asset", "Bank", "100.00", "275.00"), result.rows)
        self.assertIn(("Total assets", "", "100.00", "275.00"), result.rows)

    def test_cash_flow_opening_and_closing_cash_chain_across_columns(self):
        result = run("cash_flow", "year")
        self.assertIn(("Opening cash", "0.00", "100.00", "0.00"), result.rows)
        self.assertIn(("Closing cash", "100.00", "275.00", "275.00"), result.rows)

    def test_trial_balance_by_year(self):
        result = run("trial_balance", "year")
        self.assertEqual(result.rows[0], ("Account", "2023", "2024"))
        self.assertIn(("Bank", "100.00", "275.00"), result.rows)

    def test_partial_years_are_labelled_and_clipped_to_the_range(self):
        result = run("profit_and_loss", "year", start="2023-06-01", end="2024-06-30")
        self.assertEqual(result.rows[0], ("Section", "Account", "2023 (part)", "2024 (part)", "Total"))
        self.assertIn(("Net income", "", "0.00", "200.00", "200.00"), result.rows)

    def test_fiscal_year_is_named_by_the_year_in_which_it_starts(self):
        result = run("profit_and_loss", "year", start="2023-07-01", end="2025-06-30",
                     fiscal_start_month=7)
        self.assertEqual(result.rows[0], ("Section", "Account", "FY2023", "FY2024", "Total"))
        self.assertIn(("Net income", "", "200.00", "-25.00", "175.00"), result.rows)


class QuarterAndMonthColumnTests(unittest.TestCase):
    def test_quarters(self):
        result = run("profit_and_loss", "quarter", start="2024-01-01")
        self.assertEqual(result.rows[0][2:], ("Q1 2024", "Q2 2024", "Q3 2024", "Q4 2024", "Total"))
        self.assertEqual(result.rows[-1][2:], ("0.00", "200.00", "-30.00", "5.00", "175.00"))

    def test_months(self):
        result = run("profit_and_loss", "month", start="2024-04-01", end="2024-05-31")
        self.assertEqual(result.rows[0][2:], ("2024-04", "2024-05", "Total"))

    def test_too_many_columns_is_refused_not_truncated(self):
        result = run("profit_and_loss", "month", start="2015-01-01")
        self.assertEqual(result.state, "unavailable")
        self.assertIn("60", result.reason)
        self.assertEqual(result.rows, ())

    def test_general_ledger_has_no_comparison_columns(self):
        result = run("general_ledger", "year", account="bank")
        self.assertEqual(result.state, "unavailable")

    def test_unknown_column_choice_is_refused(self):
        with self.assertRaises(ValueError):
            run("profit_and_loss", "week")


class ExportTests(unittest.TestCase):
    def test_xlsx_writes_every_amount_column_as_a_number(self):
        import openpyxl
        data = export_report(run("profit_and_loss", "year"), "xlsx")
        rows = list(openpyxl.load_workbook(io.BytesIO(data)).active.values)
        self.assertEqual(rows[-1][2:], (100.0, 175.0, 275.0))

    def test_pdf_splits_wide_tables_and_repeats_the_labels(self):
        from pypdf import PdfReader
        data = export_report(run("profit_and_loss", "month", start="2024-01-01"), "pdf")
        text = " ".join(" ".join(page.extract_text() for page in PdfReader(io.BytesIO(data)).pages).split())
        self.assertGreaterEqual(text.count("Net income"), 2)
        self.assertIn("2024-12", text)
        self.assertIn("Total", text)
