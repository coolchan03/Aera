import csv
import io
import unittest

import openpyxl
from pypdf import PdfReader

from aera.package import Cover
from aera.package_bundle import BundleError, PackageBundle, Table, bundle_to_csv, bundle_to_html, bundle_to_pdf, bundle_to_xlsx

COVER = Cover(title="Q1 package", entity="Synthetic Co", period="2026-Q1", prepared_by="synthetic", source_revision=7)
TABLES = (
    Table("Income Statement", (["Line", "Amount"], ["Sales, \"gross\"", "500.00"], ["Refunds", "-20.00"]),
          footnotes=("f1",)),
    Table("Balance Sheet", (["Account", "Amount"], ["Cash", "900.00"], ["<b>Loan</b>", "-300.00"])),
)
FOOTNOTES = {"f1": "Synthetic note on sales & refunds."}
EXPECTED_VALUES = ["500.00", "-20.00", "900.00", "-300.00"]


def bundle():
    return PackageBundle(COVER, TABLES, FOOTNOTES)


def csv_cells(text):
    return {cell for row in csv.reader(io.StringIO(text)) for cell in row}


def xlsx_cells(data):
    wb = openpyxl.load_workbook(io.BytesIO(data))
    cells = set()
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for c in row:
                if c.value is None:
                    continue
                if isinstance(c.value, (int, float)) and not isinstance(c.value, bool):
                    cells.add(f"{c.value:.2f}")
                else:
                    cells.add(str(c.value))
    return cells


class BundleValidationTests(unittest.TestCase):
    def test_unknown_footnote_reference_rejected(self):
        with self.assertRaises(BundleError):
            PackageBundle(COVER, (Table("T", (["a"], ["b"]), footnotes=("missing",)),), FOOTNOTES)

    def test_unused_footnote_rejected(self):
        with self.assertRaises(BundleError):
            PackageBundle(COVER, TABLES, {"f1": "x", "f9": "unused"})

    def test_ragged_table_rejected(self):
        with self.assertRaises(BundleError):
            Table("T", (["a", "b"], ["1"]))


class BundleRenderTests(unittest.TestCase):
    def test_html_has_cover_tables_footnotes_and_escapes_text(self):
        text = bundle_to_html(bundle())
        self.assertIn("Q1 package", text)
        self.assertIn("Income Statement", text)
        self.assertIn("Balance Sheet", text)
        self.assertIn("Synthetic note on sales &amp; refunds.", text)
        self.assertIn("&lt;b&gt;Loan&lt;/b&gt;", text)
        self.assertNotIn("<b>Loan</b>", text)

    def test_csv_quotes_values_and_keeps_all_table_rows(self):
        cells = csv_cells(bundle_to_csv(bundle()))
        self.assertIn('Sales, "gross"', cells)
        for value in EXPECTED_VALUES:
            self.assertIn(value, cells)

    def test_every_format_carries_the_same_table_values(self):
        html_text = bundle_to_html(bundle())
        csv_text = bundle_to_csv(bundle())
        xlsx_values = xlsx_cells(bundle_to_xlsx(bundle()))
        reader = PdfReader(io.BytesIO(bundle_to_pdf(bundle())))
        pdf_text = "".join(page.extract_text() or "" for page in reader.pages)
        for value in EXPECTED_VALUES:
            with self.subTest(value=value):
                self.assertIn(value, html_text)
                self.assertIn(value, csv_text)
                self.assertIn(value, xlsx_values)
                self.assertIn(value, pdf_text)
        self.assertIn("Synthetic note", pdf_text)
        self.assertIn("Q1 package", pdf_text)

    def test_xlsx_has_one_sheet_per_table_plus_cover(self):
        wb = openpyxl.load_workbook(io.BytesIO(bundle_to_xlsx(bundle())))
        self.assertEqual(len(wb.worksheets), 3)
