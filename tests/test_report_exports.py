import unittest
from io import BytesIO
from zipfile import ZipFile

from aera.report_exports import export_csv, export_html, export_pdf, export_xlsx
from aera.reports import ReportEngine, SourcePosting
from datetime import date


class ReportExportTests(unittest.TestCase):
    def setUp(self):
        self.report = ReportEngine().build(
            (SourcePosting("cash", "ASSET", "100.00", date(2026, 1, 1), "source", "cash", "operating"),
             SourcePosting("payable", "LIABILITY", "-40.00", date(2026, 1, 1), "bill", "cash")),
            basis="cash", generation=2, book_hash="a" * 64)

    def test_csv_export_contains_provenance_and_quoted_values(self):
        output = export_csv(self.report)
        self.assertIn("basis,cash", output)
        self.assertIn("generation,2", output)
        self.assertIn("period_start,", output)
        self.assertIn("cash,100.00", output)
        self.assertIn("operating,100.00", output)
        self.assertIn("ASSET,cash,100.00", output)
        self.assertIn("source,2026-01-01,cash,100.00", output)
        self.assertIn("2026,cash,100.00", output)

    def test_html_export_escapes_account_ids(self):
        output = export_html(self.report)
        self.assertIn("<table>", output)
        self.assertIn("cash", output)
        self.assertNotIn("<script", output.lower())
        self.assertIn("operating", output)
        self.assertIn("payable", output)
        self.assertIn("source", output)
        self.assertIn("Annual", output)
        self.assertIn("Period:", output)

    def test_xlsx_export_contains_provenance_and_trial_balance(self):
        output = export_xlsx(self.report)
        with ZipFile(BytesIO(output)) as archive:
            sheet = archive.read("xl/worksheets/sheet1.xml").decode("utf-8")
        self.assertIn("basis", sheet)
        self.assertIn("cash", sheet)
        self.assertIn("100.00", sheet)
        self.assertIn("book_hash", sheet)
        self.assertIn("operating", sheet)
        self.assertIn("payable", sheet)
        self.assertIn("source", sheet)
        self.assertIn("2026", sheet)
        self.assertIn("period_start", sheet)

    def test_pdf_export_contains_provenance_and_trial_balance(self):
        output = export_pdf(self.report)
        self.assertTrue(output.startswith(b"%PDF-1.4"))
        self.assertIn(b"Basis: cash", output)
        self.assertIn(b"cash 100.00", output)
        self.assertIn(b"operating 100.00", output)
        self.assertIn(b"payable -40.00", output)
        self.assertIn(b"source 2026-01-01 cash 100.00", output)
        self.assertIn(b"2026 cash 100.00", output)
        self.assertIn(b"Period:", output)
        self.assertIn(b"%%EOF", output)


if __name__ == "__main__":
    unittest.main()
