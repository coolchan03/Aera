import unittest
from decimal import Decimal

from aera.checks import CheckError, CheckLayout, LayoutField


class CheckLayoutTests(unittest.TestCase):
    def test_fields_must_lie_within_caller_supplied_page(self):
        layout = CheckLayout(Decimal("215.90"), Decimal("88.90"), (
            LayoutField("amount", Decimal("170"), Decimal("20"), Decimal("40"), Decimal("8")),
        ))
        self.assertEqual(layout.field("amount").x, Decimal("170"))

    def test_field_outside_page_is_rejected(self):
        with self.assertRaises(CheckError):
            CheckLayout(Decimal("215.90"), Decimal("88.90"), (
                LayoutField("amount", Decimal("200"), Decimal("20"), Decimal("40"), Decimal("8")),
            ))

    def test_duplicate_field_names_are_rejected(self):
        with self.assertRaises(CheckError):
            CheckLayout(Decimal("215.90"), Decimal("88.90"), (
                LayoutField("payee", Decimal("1"), Decimal("1"), Decimal("10"), Decimal("5")),
                LayoutField("payee", Decimal("2"), Decimal("2"), Decimal("10"), Decimal("5")),
            ))
