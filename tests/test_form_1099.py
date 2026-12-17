import unittest
from decimal import Decimal as D

from aera.forms import validate_payee_record


def rec(**kw):
    base = dict(tax_year=2026, payee_name="Synthetic Contractor LLC", tin="12-3456789",
                address_line="1 Synthetic Way", city="Testville", state="OH", zip_code="43000",
                box_amounts={"1": D("1200.00")})
    base.update(kw)
    return base


def kinds(record):
    return sorted(i.code for i in validate_payee_record(record))


class PayeeRecordTests(unittest.TestCase):
    def test_complete_record_has_no_structural_issues(self):
        self.assertEqual(kinds(rec()), [])

    def test_ssn_and_ein_shapes_are_both_accepted(self):
        self.assertEqual(kinds(rec(tin="123-45-6789")), [])
        self.assertEqual(kinds(rec(tin="123456789")), [])

    def test_malformed_tin_is_flagged(self):
        for bad in ("12-345678", "ABCDEFGHI", "", "123-45-678"):
            with self.subTest(tin=bad):
                self.assertIn("tin_format", kinds(rec(tin=bad)))

    def test_missing_required_fields_are_flagged_individually(self):
        record = rec()
        del record["payee_name"], record["zip_code"]
        self.assertEqual(kinds(record), ["missing_field", "missing_field"])

    def test_negative_and_float_amounts_are_flagged(self):
        self.assertIn("amount_invalid", kinds(rec(box_amounts={"1": D("-1.00")})))
        self.assertIn("amount_invalid", kinds(rec(box_amounts={"1": 5.0})))

    def test_no_reportable_amounts_is_flagged(self):
        self.assertIn("no_amounts", kinds(rec(box_amounts={})))

    def test_bad_state_code_and_zip_are_flagged(self):
        self.assertIn("state_format", kinds(rec(state="Ohio")))
        self.assertIn("zip_format", kinds(rec(zip_code="4300")))
        self.assertEqual(kinds(rec(zip_code="43000-1234")), [])

    def test_implausible_tax_year_is_flagged(self):
        self.assertIn("tax_year", kinds(rec(tax_year=1999)))


if __name__ == "__main__":
    unittest.main()
