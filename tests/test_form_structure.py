import unittest
from datetime import date
from decimal import Decimal

from aera.forms import FormSpec, FormSpecError, validate_form_structure

SPEC = FormSpec("SYNTHETIC-A", (
    ("payer_name", str),
    ("tax_year", int),
    ("wages", Decimal),
    ("paid_on", date),
))


class FormStructureTests(unittest.TestCase):
    def good(self, **changes):
        record = {"payer_name": "Synthetic Co", "tax_year": 2026, "wages": Decimal("10.00"),
                  "paid_on": date(2026, 1, 5)}
        record.update(changes)
        return record

    def test_complete_record_has_no_issues(self):
        self.assertEqual(validate_form_structure(SPEC, self.good()), ())

    def test_missing_field_is_reported(self):
        issues = validate_form_structure(SPEC, {k: v for k, v in self.good().items() if k != "wages"})
        self.assertEqual([(i.code, i.field) for i in issues], [("missing", "wages")])

    def test_wrong_type_is_reported_and_float_is_not_accepted_for_decimal(self):
        issues = validate_form_structure(SPEC, self.good(wages=10.0))
        self.assertEqual([(i.code, i.field) for i in issues], [("type", "wages")])

    def test_bool_is_not_accepted_for_int(self):
        issues = validate_form_structure(SPEC, self.good(tax_year=True))
        self.assertEqual([(i.code, i.field) for i in issues], [("type", "tax_year")])

    def test_spec_rejects_duplicate_or_unknown_types(self):
        with self.assertRaises(FormSpecError):
            FormSpec("X", (("a", str), ("a", int)))
        with self.assertRaises(FormSpecError):
            FormSpec("X", (("a", float),))

    def test_result_makes_no_filing_claim(self):
        self.assertEqual(SPEC.disclaimer, "structure check only; no IRS acceptance or filing readiness is claimed")


if __name__ == "__main__":
    unittest.main()
