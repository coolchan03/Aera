import unittest

from aera.imports import parse_clipboard, ImportFormatError


class ClipboardTests(unittest.TestCase):
    def test_tab_separated_paste_is_parsed_with_source_row(self):
        rows = parse_clipboard("Date\tDescription\tAmount\n2026-01-05\tSynthetic deposit\t125.25\n")
        self.assertEqual(rows[0].source_row, 2)
        self.assertEqual(rows[0].fields["Amount"], "125.25")

    def test_comma_separated_paste_is_also_accepted(self):
        rows = parse_clipboard("Date,Amount\n2026-01-05,1.00\n")
        self.assertEqual(rows[0].fields["Amount"], "1.00")

    def test_empty_paste_is_rejected(self):
        with self.assertRaises(ImportFormatError):
            parse_clipboard("   \n")


if __name__ == "__main__":
    unittest.main()
