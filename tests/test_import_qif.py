import unittest

from aera.imports import parse_qif, ImportFormatError


QIF = b"""!Type:Bank
D1/5/2026
T125.25
PSynthetic deposit
^
D1/6/2026
T-3.10
MSynthetic fee
^
"""


class QifImportTests(unittest.TestCase):
    def test_parses_records_with_exact_amounts_and_iso_dates(self):
        rows = parse_qif(QIF)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0].posted, "2026-01-05")
        self.assertEqual(rows[0].amount, "125.25")
        self.assertEqual(rows[0].payee, "Synthetic deposit")
        self.assertEqual(rows[1].amount, "-3.10")
        self.assertEqual(rows[1].memo, "Synthetic fee")

    def test_identical_record_hash_is_stable(self):
        self.assertEqual(parse_qif(QIF)[0].content_hash, parse_qif(QIF)[0].content_hash)

    def test_record_without_amount_is_rejected(self):
        with self.assertRaises(ImportFormatError):
            parse_qif(b"!Type:Bank\nD1/5/2026\nPNo amount\n^\n")

    def test_non_bank_type_is_rejected(self):
        with self.assertRaises(ImportFormatError):
            parse_qif(b"!Type:Invst\nD1/5/2026\nT1.00\n^\n")


if __name__ == "__main__":
    unittest.main()
