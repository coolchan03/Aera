"""Form and revision matrix: no invented revisions or false support claims."""
import csv
import io
import unittest

from aera import form_matrix


class FormMatrixTests(unittest.TestCase):
    def test_required_forms_are_listed(self):
        names = {row.form for row in form_matrix.matrix()}
        for form in ("W-2", "W-3", "W-4", "W-9", "1099-NEC", "1099-MISC", "1096", "940", "941",
                     "944", "W-2c", "1099 correction"):
            self.assertIn(form, names)
        self.assertEqual(len(names), 12)

    def test_supported_rows_have_official_source_and_checked_date(self):
        for row in form_matrix.supported_rows():
            with self.subTest(form=row.form):
                self.assertTrue(row.source_url.startswith("https://"))
                self.assertEqual(row.checked_on, "2026-12-20")
                self.assertEqual(row.status, "supported_partial")
                self.assertEqual(row.efile, "not built")
                self.assertIn(row.copy_a, ("left blank", "not applicable"))

    def test_unsupported_rows_have_no_source_claim_and_no_fill(self):
        for row in form_matrix.unsupported_rows():
            with self.subTest(form=row.form):
                self.assertEqual(row.status, "not_built")
                self.assertEqual(row.source_url, "")
                self.assertEqual(row.checked_on, "")
                self.assertFalse(row.official_fill)
                self.assertFalse(row.draft_worksheet)
        self.assertEqual(form_matrix.summary(),
                         {"total": 12, "supported_partial": 11, "not_built": 1})

    def test_csv_and_rows_are_deterministic_and_complete(self):
        text = form_matrix.matrix_csv()
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual(len(rows), 12)
        self.assertEqual(list(rows[0]), list(form_matrix.COLUMNS))
        self.assertEqual(text, form_matrix.matrix_csv())
        self.assertEqual(form_matrix.get("941").revision, "2026 (Rev. March 2026)")
        self.assertEqual(form_matrix.get("944").status, "supported_partial")
        self.assertEqual(form_matrix.get("1099 correction").status, "not_built")
        self.assertIsNone(form_matrix.get("not a form"))


if __name__ == "__main__":
    unittest.main()
