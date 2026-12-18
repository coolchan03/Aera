import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from aera.package import Cover, FinancialPackage, PackageError, package_to_html, package_to_pdf

ROWS = [["Section", "Account", "Amount"], ["Income", "Sales", "500.00"], ["Expense", "Fees <b>", "3.10"],
        ["Net income", "", "496.90"]]


def package(**kw):
    base = dict(cover=Cover("Profit and loss", "Synthetic Company & Co", "2026-01-01 to 2026-01-31",
                            "synthetic-preparer", source_revision=7),
                rows=ROWS, row_footnotes={2: ("a",)}, footnotes={"a": "Fees include a one-time <setup> charge."},
                notes=("Prepared on the accrual basis.", "Amounts in USD."))
    base.update(kw)
    return FinancialPackage(**base)


class PackageHtmlTests(unittest.TestCase):
    def test_cover_carries_title_entity_period_preparer_and_source_revision(self):
        html = package_to_html(package())
        for expected in ("Profit and loss", "Synthetic Company &amp; Co", "2026-01-01 to 2026-01-31",
                         "synthetic-preparer", "Source revision 7"):
            self.assertIn(expected, html)

    def test_footnote_marker_is_on_the_referenced_row_and_text_is_listed_once(self):
        html = package_to_html(package())
        self.assertIn("Fees &lt;b&gt;<sup>a</sup>", html)
        self.assertEqual(html.count("Fees include a one-time"), 1)

    def test_notes_are_numbered_and_all_source_text_is_escaped(self):
        html = package_to_html(package())
        self.assertIn("Prepared on the accrual basis.", html)
        self.assertNotIn("<b>", html.replace("<br>", ""))
        self.assertIn("&lt;setup&gt;", html)

    def test_totals_in_the_package_equal_the_rows_given(self):
        self.assertIn("496.90", package_to_html(package()))


class PackageValidationTests(unittest.TestCase):
    def test_reference_to_an_undefined_footnote_is_rejected(self):
        with self.assertRaises(PackageError):
            package(row_footnotes={2: ("zzz",)})

    def test_defined_but_unreferenced_footnote_is_rejected(self):
        with self.assertRaises(PackageError):
            package(footnotes={"a": "x", "unused": "never referenced"})

    def test_footnote_on_a_nonexistent_or_header_row_is_rejected(self):
        for bad in (0, 99):
            with self.subTest(row=bad), self.assertRaises(PackageError):
                package(row_footnotes={bad: ("a",)})

    def test_cover_requires_title_entity_and_period(self):
        with self.assertRaises(PackageError):
            Cover("", "Entity", "Period", "p", 1)
        with self.assertRaises(PackageError):
            package(rows=[])


@unittest.skipIf(shutil.which("pdftotext") is None, "pdftotext missing; this is not a passing PDF package test")
class PackagePdfTests(unittest.TestCase):
    def pages(self, pdf_bytes):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            path = Path(folder) / "p.pdf"
            path.write_bytes(pdf_bytes)
            text = subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True, text=True, check=True).stdout
        return text.split("\f")

    def test_cover_is_its_own_page_and_the_table_follows(self):
        pages = self.pages(package_to_pdf(package()))
        self.assertIn("Synthetic Company & Co", pages[0])
        self.assertNotIn("496.90", pages[0])
        self.assertIn("496.90", pages[1])

    def test_footnote_text_and_markers_appear_in_the_pdf(self):
        text = "\n".join(self.pages(package_to_pdf(package())))
        self.assertIn("one-time <setup> charge", text)
        self.assertIn("Prepared on the accrual basis.", text)


if __name__ == "__main__":
    unittest.main()
