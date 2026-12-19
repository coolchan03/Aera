import tempfile
import unittest
from pathlib import Path

from aera import export, report_footnotes
from aera.company import CompanyService
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine

ROWS = [["Section", "Amount"], ["Income", "500.00"], ["Net income", "500.00"]]


class ReportFootnoteTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "footnotes.aera"
        CompanyService(DemoEngine()).create(self.path, name="Synthetic Footnotes")
        self.store = CompanyStore(self.path)

    def test_default_note_applies_when_nothing_is_saved(self):
        self.assertEqual(report_footnotes.load_notes(self.store),
                         ["These reports have not been audited."])

    def test_save_and_reload_notes(self):
        saved = report_footnotes.save_notes(self.store, ["These reports have not been audited.",
                                                         "  Amounts are rounded to cents. "])
        self.assertEqual(saved, ["These reports have not been audited.", "Amounts are rounded to cents."])
        self.assertEqual(report_footnotes.load_notes(CompanyStore(self.path)), saved)
        self.assertEqual(report_footnotes.notes_for_store(CompanyStore(self.path)), saved)

    def test_empty_list_means_no_footnotes(self):
        self.assertEqual(report_footnotes.save_notes(self.store, []), [])
        self.assertEqual(report_footnotes.load_notes(CompanyStore(self.path)), [])
        self.assertEqual(report_footnotes.append_csv_footnotes("a,b\n1,2\n", []), "a,b\n1,2\n")

    def test_reset_returns_to_the_default_note(self):
        report_footnotes.save_notes(self.store, ["Typed by the owner."])
        self.assertEqual(report_footnotes.reset_notes(self.store),
                         ["These reports have not been audited."])
        self.assertEqual(report_footnotes.load_notes(CompanyStore(self.path)),
                         ["These reports have not been audited."])

    def test_bad_input_is_refused_and_nothing_is_saved(self):
        for bad in ("text", [""], ["   "], ["x" * 301], ["line1\nline2"], [1], ["a"] * 11, None):
            with self.assertRaises(report_footnotes.ReportFootnotesError, msg=repr(bad)):
                report_footnotes.save_notes(self.store, bad)
        self.assertEqual(report_footnotes.load_notes(CompanyStore(self.path)),
                         ["These reports have not been audited."])

    def test_damaged_saved_data_is_refused(self):
        from aera.company_records import update_group
        update_group(self.store, report_footnotes.GROUP, report_footnotes._empty_group,
                     lambda _group: ({"notes": ["x" * 400]}, None))
        with self.assertRaises(report_footnotes.ReportFootnotesError):
            report_footnotes.load_notes(CompanyStore(self.path))
        self.assertEqual(report_footnotes.notes_for_store(CompanyStore(self.path)), ())

    def test_csv_export_adds_footnotes_below_the_table(self):
        notes = ["These reports have not been audited.", "Typed, with a comma"]
        text = export.to_csv(ROWS, footnotes=notes)
        self.assertIn('Net income,500.00\n\nFootnote: These reports have not been audited.\n"', text)
        self.assertIn('"Footnote: Typed, with a comma"', text)
        self.assertNotIn("Footnote", export.to_csv(ROWS))

    def test_html_export_escapes_footnotes(self):
        text = export.to_html(ROWS, "Trial balance", footnotes=["<script>alert(1)</script>"])
        self.assertIn('<section class="footnotes">', text)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", text)
        self.assertNotIn("<script>", text)
        self.assertNotIn("footnotes", export.to_html(ROWS, "Trial balance"))

    def test_xlsx_export_adds_footnote_rows(self):
        try:
            import openpyxl
        except ImportError:
            self.skipTest("openpyxl not installed")
        import io
        data = export.to_xlsx(ROWS, "Trial balance", footnotes=["These reports have not been audited."])
        sheet = openpyxl.load_workbook(io.BytesIO(data)).active
        values = [list(row) for row in sheet.iter_rows(values_only=True)]
        self.assertEqual(values[-1][0], "Footnote: These reports have not been audited.")
        self.assertTrue(all(value is None for value in values[-1][1:]))

    def test_pdf_export_accepts_footnotes(self):
        try:
            import reportlab  # noqa: F401
        except ImportError:
            self.skipTest("reportlab not installed")
        data = export.to_pdf(ROWS, "Trial balance", footnotes=["These reports have not been audited."])
        self.assertTrue(data.startswith(b"%PDF"))
        self.assertTrue(export.to_pdf(ROWS, "Trial balance").startswith(b"%PDF"))

    def test_append_csv_footnotes_keeps_the_original_rows(self):
        text = report_footnotes.append_csv_footnotes("State,Amount\nTX,1.00\n", ["Not audited."])
        self.assertEqual(text, "State,Amount\nTX,1.00\n\nFootnote: Not audited.\n")
        self.assertEqual(report_footnotes.append_csv_footnotes("State,Amount\nTX,1.00", ["Not audited."]),
                         "State,Amount\nTX,1.00\n\nFootnote: Not audited.\n")

    def test_export_report_passes_footnotes(self):
        from aera.ui.report_view import ReportResult, export_report
        result = ReportResult("trial_balance", "Trial Balance", (("Section", "Amount"), ("Income", "1.00")))
        text = export_report(result, "csv", footnotes=["These reports have not been audited."])
        self.assertIn("Footnote: These reports have not been audited.", text)
        self.assertNotIn("Footnote", export_report(result, "csv"))


if __name__ == "__main__":
    unittest.main()
