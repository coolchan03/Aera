import unittest

from aera.imports import parse_csv, ImportRow, ImportFormatError


SAMPLE = (
    "Date,Description,Amount\n"
    "2026-01-05,Synthetic deposit,125.25\n"
    "2026-01-06,Synthetic fee,-3.10\n"
)


class CsvImportTests(unittest.TestCase):
    def test_parses_rows_with_source_row_number_and_hash(self):
        rows = parse_csv(SAMPLE.encode("utf-8"))
        self.assertEqual(len(rows), 2)
        self.assertIsInstance(rows[0], ImportRow)
        self.assertEqual(rows[0].source_row, 2)
        self.assertEqual(rows[0].fields["Description"], "Synthetic deposit")
        self.assertEqual(rows[0].fields["Amount"], "125.25")
        self.assertEqual(len(rows[0].content_hash), 64)

    def test_identical_content_has_identical_hash_and_duplicate_key(self):
        rows = parse_csv(SAMPLE.encode("utf-8"))
        again = parse_csv(SAMPLE.encode("utf-8"))
        self.assertEqual(rows[0].content_hash, again[0].content_hash)
        self.assertNotEqual(rows[0].content_hash, rows[1].content_hash)

    def test_amount_is_kept_as_exact_decimal_string(self):
        rows = parse_csv(b"Date,Amount\n2026-01-05,0.10\n")
        self.assertEqual(rows[0].fields["Amount"], "0.10")

    def test_missing_header_column_is_rejected(self):
        with self.assertRaises(ImportFormatError):
            parse_csv(b"Date,Description\n2026-01-05,x\n", required=("Date", "Amount"))

    def test_empty_file_is_rejected(self):
        with self.assertRaises(ImportFormatError):
            parse_csv(b"")

    def test_quoted_comma_and_unicode_are_preserved(self):
        rows = parse_csv('Date,Description\n2026-01-05,"Synthetic, café"\n'.encode("utf-8"))
        self.assertEqual(rows[0].fields["Description"], "Synthetic, café")


if __name__ == "__main__":
    unittest.main()
