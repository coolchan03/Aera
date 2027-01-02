import csv
import io
import unittest
from pathlib import Path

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
    return {str(c.value) for ws in wb.worksheets for row in ws.iter_rows() for c in row if c.value is not None}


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


ROOT = Path(__file__).resolve().parents[1]


class OcrPackagingTests(unittest.TestCase):
    """The Windows build wiring for bundled OCR, checked as text because this runner is Linux."""

    def test_ocr_requirements_pin_versions(self):
        text = (ROOT / "packaging" / "requirements-ocr.txt").read_text(encoding="utf-8")
        self.assertIn("pypdfium2==5.15.2", text)
        self.assertIn("pillow==11.3.0", text)
        self.assertNotIn("--pre", text)

    def test_windows_spec_bundles_tesseract_and_pdfium_and_fails_closed(self):
        spec = (ROOT / "packaging" / "aera-windows.spec").read_text(encoding="utf-8")
        compile(spec, "aera-windows.spec", "exec")
        for needle in ("AERA_REQUIRE_BUNDLED_OCR", "AERA_TESSERACT_BUNDLE_DIR", "tesseract.exe", "eng.traineddata",
                       "OCR_DATAS.append((OCR_DIR, \"tesseract\"))", "collect_all(package", "pypdfium2_raw",
                       "aera.ui.statement_viewer"):
            with self.subTest(needle=needle):
                self.assertIn(needle, spec)

    def test_tesseract_staging_script_pins_version_and_checksum(self):
        script = (ROOT / "packaging" / "stage-tesseract.ps1").read_text(encoding="utf-8")
        for needle in ("5.5.6.20261219", "tesseract-ocr-w64-setup-$Version.exe",
                       "094084a2c183be3b2d834ae5e15a942ebb85695ea164b1364e50d650c931d7e8",
                       "Get-FileHash", "\"/S\", \"/D=$Target\"", "eng.traineddata"):
            with self.subTest(needle=needle):
                self.assertIn(needle, script)

    def test_windows_workflows_install_ocr_stage_tesseract_and_require_it(self):
        for name in ("windows-build.yml", "windows-bundled-build.yml", "windows-exe-selfcheck.yml"):
            text = (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")
            with self.subTest(workflow=name):
                self.assertIn("packaging/requirements-ocr.txt", text)
                self.assertIn("stage-tesseract.ps1", text)
                self.assertIn("AERA_REQUIRE_BUNDLED_OCR", text)
                self.assertIn("eng.traineddata", text)
        build = (ROOT / ".github" / "workflows" / "windows-build.yml").read_text(encoding="utf-8")
        self.assertIn("AERA_TESSERACT: ${{ github.workspace }}/build/tesseract/tesseract.exe", build)

    def test_windows_build_script_stages_ocr_for_packages(self):
        text = (ROOT / "scripts" / "build-windows.ps1").read_text(encoding="utf-8")
        self.assertIn("packaging\\requirements-ocr.txt", text)
        self.assertIn("stage-tesseract.ps1", text)
        self.assertIn("AERA_REQUIRE_BUNDLED_OCR", text)

    def test_ocr_license_texts_are_kept_for_the_bundle(self):
        for name in ("Tesseract-Apache-2.0.txt", "PDFium-Apache-2.0.txt", "pypdfium2-BSD-3-Clause.txt"):
            path = ROOT / "packaging" / "licenses" / name
            with self.subTest(name=name):
                self.assertTrue(path.is_file(), name)
                self.assertGreater(path.stat().st_size, 1000, name)


class FormulaTextTests(unittest.TestCase):
    def test_a_name_that_looks_like_a_formula_is_never_calculated(self):
        import io
        import openpyxl
        from aera.package import Cover
        from aera.package_bundle import PackageBundle, Table, bundle_to_csv, bundle_to_xlsx
        bad = '=HYPERLINK("http://example.invalid","x")'
        bundle = PackageBundle(Cover("T", "E", "P", "me", "1"),
                               (Table("Balances", (("Account", "Amount"), (bad, "-5.00"))),))
        self.assertIn('"\'=HYPERLINK', bundle_to_csv(bundle))
        self.assertIn(",-5.00", bundle_to_csv(bundle))  # a negative amount stays a number
        book = openpyxl.load_workbook(io.BytesIO(bundle_to_xlsx(bundle)))
        cell = book["Balances"]["A2"]
        self.assertEqual((cell.value, cell.data_type), (bad, "s"))
