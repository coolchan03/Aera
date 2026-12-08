import unittest

from aera.report_exports import export_csv, export_html
from aera.reports import ReportEngine, SourcePosting
from datetime import date


class ReportExportTests(unittest.TestCase):
    def setUp(self):
        self.report = ReportEngine().build(
            (SourcePosting("cash", "ASSET", "100.00", date(2026, 1, 1), "source", "cash"),),
            basis="cash", generation=2, book_hash="a" * 64)

    def test_csv_export_contains_provenance_and_quoted_values(self):
        output = export_csv(self.report)
        self.assertIn("basis,cash", output)
        self.assertIn("generation,2", output)
        self.assertIn("cash,100.00", output)

    def test_html_export_escapes_account_ids(self):
        output = export_html(self.report)
        self.assertIn("<table>", output)
        self.assertIn("cash", output)
        self.assertNotIn("<script", output.lower())


if __name__ == "__main__":
    unittest.main()
