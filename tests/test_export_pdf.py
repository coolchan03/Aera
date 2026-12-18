import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from aera.export import to_pdf

try:
    import reportlab  # noqa: F401
except ImportError:  # pragma: no cover
    reportlab = None

ROWS = [["Section", "Account", "Amount"], ["Income", "Sales", "500.00"], ["Expense", "Fees <b>", "3.10"],
        ["Net income", "", "496.90"]]


def extract(pdf_bytes):
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        path = Path(folder) / "out.pdf"
        path.write_bytes(pdf_bytes)
        return subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True, text=True, check=True).stdout


@unittest.skipIf(reportlab is None or shutil.which("pdftotext") is None,
                 "reportlab or pdftotext missing; this is not a passing PDF test")
class PdfExportTests(unittest.TestCase):
    def test_output_is_a_pdf(self):
        self.assertTrue(to_pdf(ROWS, title="Profit and loss").startswith(b"%PDF"))

    def test_title_labels_and_totals_are_present_in_the_text(self):
        text = extract(to_pdf(ROWS, title="Profit and loss"))
        for expected in ("Profit and loss", "Sales", "500.00", "3.10", "496.90", "Net income"):
            self.assertIn(expected, text)

    def test_markup_in_source_text_is_shown_literally(self):
        self.assertIn("Fees <b>", extract(to_pdf(ROWS, title="x")))


if __name__ == "__main__":
    unittest.main()
