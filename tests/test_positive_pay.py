import csv
import io
import unittest
from decimal import Decimal as D

from aera.checks import CheckRegister, positive_pay_csv


def register():
    r = CheckRegister("Checking", 1001)
    r, c1 = r.issue("2026-01-05", 'Vendor, "A" LLC', D("100.00"))
    r, c2 = r.issue("2026-01-06", "Café Synthétique", D("50.50"))
    return r.void(c2.number, reason="wrong amount", by="x")


class PositivePayTests(unittest.TestCase):
    def parse(self, text):
        return list(csv.reader(io.StringIO(text)))

    def test_header_marks_the_file_as_generic(self):
        text = positive_pay_csv(register())
        self.assertTrue(text.startswith("# Generic positive pay file"))

    def test_rows_hold_account_number_date_exact_amount_payee_and_status(self):
        rows = [r for r in self.parse(positive_pay_csv(register())) if r and not r[0].startswith("#")]
        self.assertEqual(rows[0], ["account", "check_number", "issue_date", "amount", "payee", "status"])
        self.assertEqual(rows[1], ["Checking", "1001", "2026-01-05", "100.00", 'Vendor, "A" LLC', "issued"])
        self.assertEqual(rows[2][3:], ["50.50", "Café Synthétique", "void"])

    def test_empty_register_yields_header_only(self):
        rows = [r for r in self.parse(positive_pay_csv(CheckRegister("Checking", 1))) if r and not r[0].startswith("#")]
        self.assertEqual(len(rows), 1)

    def test_control_totals_are_included_for_the_bank_to_tie_out(self):
        text = positive_pay_csv(register())
        self.assertIn("# issued_count=1 issued_total=100.00", text)


if __name__ == "__main__":
    unittest.main()
