import unittest

from aera.imports import parse_iif, ImportFormatError


IIF = (
    "!TRNS\tTRNSTYPE\tDATE\tACCNT\tAMOUNT\tNAME\tMEMO\n"
    "!SPL\tTRNSTYPE\tDATE\tACCNT\tAMOUNT\tMEMO\n"
    "!ENDTRNS\n"
    "TRNS\tDEPOSIT\t01/05/2026\tChecking\t125.25\tSynthetic payer\tdeposit\n"
    "SPL\tDEPOSIT\t01/05/2026\tIncome\t-125.25\tdeposit\n"
    "ENDTRNS\n"
).encode("utf-8")


class IifImportTests(unittest.TestCase):
    def test_parses_trns_rows_with_exact_amount_and_iso_date(self):
        rows = parse_iif(IIF)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].posted, "2026-01-05")
        self.assertEqual(rows[0].account, "Checking")
        self.assertEqual(rows[0].amount, "125.25")
        self.assertEqual(rows[0].payee, "Synthetic payer")

    def test_splits_are_kept_with_their_parent(self):
        rows = parse_iif(IIF)
        self.assertEqual(len(rows[0].splits), 1)
        self.assertEqual(rows[0].splits[0].account, "Income")
        self.assertEqual(rows[0].splits[0].amount, "-125.25")

    def test_missing_header_is_rejected(self):
        with self.assertRaises(ImportFormatError):
            parse_iif(b"TRNS\tDEPOSIT\t01/05/2026\tChecking\t1.00\n")


if __name__ == "__main__":
    unittest.main()
