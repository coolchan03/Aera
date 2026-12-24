"""Profit and loss by the job, project, class or fund tagged in entry descriptions."""
import unittest

from aera.ui.report_view import build_report

TYPES = {"bank": "ASSET", "sales": "INCOME", "paint": "EXPENSE"}


def entry(number, day, description, account, value):
    other = value[1:] if value.startswith("-") else "-" + value
    return {"command_id": f"c{number}", "posted_on": day, "description": description, "currency": "USD",
            "splits": [["bank", other], [account, value]], "native_transaction_id": f"n{number}"}


POSTINGS = [entry(1, "2026-02-01", "Deposit [Job: Kitchen] [Class: Retail]", "sales", "-900.00"),
            entry(2, "2026-02-03", "Paint [job: kitchen]", "paint", "100.00"),
            entry(3, "2026-02-04", "Paint [Job: Attic]", "paint", "40.00"),
            entry(4, "2026-02-05", "Paint for the office", "paint", "5.00"),
            entry(5, "2025-02-05", "Last year [Job: Old]", "paint", "7.00")]


class ReportByTagTests(unittest.TestCase):
    def run_report(self, kind, postings=POSTINGS, **options):
        return build_report(kind, postings, start="2026-01-01", end="2026-12-31", types=TYPES,
                            names={"paint": "Paint", "sales": "Sales"}, demo=False, **options)

    def test_one_column_a_job_with_untagged_entries_kept(self):
        result = self.run_report("by_job")
        self.assertEqual([tuple(r) for r in result.rows], [
            ("Section", "Account", "Attic", "Kitchen", "(unassigned)", "Total"),
            ("Income", "Sales", "0.00", "900.00", "0.00", "900.00"),
            ("Expense", "Paint", "40.00", "100.00", "5.00", "145.00"),
            ("Net income", "", "-40.00", "800.00", "-5.00", "755.00")])
        self.assertEqual(result.amount_columns, 4)

    def test_total_equals_the_plain_profit_and_loss(self):
        plain = self.run_report("profit_and_loss").rows[-1][-1]
        for kind in ("by_job", "by_class"):
            self.assertEqual(self.run_report(kind).rows[-1][-1], plain)

    def test_untagged_books_say_how_to_tag(self):
        result = self.run_report("by_fund")
        self.assertEqual((result.state, result.rows), ("no data", ()))
        self.assertIn("[Fund: name]", result.reason)

    def test_comparison_columns_are_refused_with_the_report_named(self):
        result = self.run_report("by_job", columns="month")
        self.assertEqual(result.state, "unavailable")
        self.assertIn("Profit and Loss by Job", result.reason)


if __name__ == "__main__":
    unittest.main()
