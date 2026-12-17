import unittest
from decimal import Decimal

from aera.tax_basis import TaxBasisError, tax_basis_presentation


class TaxBasisPresentationTests(unittest.TestCase):
    def test_management_income_sits_next_to_tax_adjusted_income(self):
        adjustments = [
            {"label": "Depreciation difference (caller input)", "amount": Decimal("-150.00"), "source": "worksheet A"},
            {"label": "Meals limitation (caller input)", "amount": Decimal("12.50"), "source": "worksheet B"},
        ]
        rows = tax_basis_presentation(Decimal("1000.00"), adjustments)
        self.assertEqual(rows["management_income"], Decimal("1000.00"))
        self.assertEqual(rows["tax_adjusted_income"], Decimal("862.50"))
        self.assertEqual([line["label"] for line in rows["lines"]],
                         ["Depreciation difference (caller input)", "Meals limitation (caller input)"])

    def test_no_adjustments_means_tax_equals_management(self):
        rows = tax_basis_presentation(Decimal("500.00"), [])
        self.assertEqual(rows["tax_adjusted_income"], Decimal("500.00"))
        self.assertTrue(rows["draft"])

    def test_adjustments_are_required_not_defaulted(self):
        with self.assertRaises(TaxBasisError):
            tax_basis_presentation(Decimal("500.00"), None)

    def test_every_adjustment_needs_label_source_and_decimal_amount(self):
        with self.assertRaises(TaxBasisError):
            tax_basis_presentation(Decimal("1"), [{"label": "", "amount": Decimal("1"), "source": "s"}])
        with self.assertRaises(TaxBasisError):
            tax_basis_presentation(Decimal("1"), [{"label": "x", "amount": Decimal("1"), "source": ""}])
        with self.assertRaises(TaxBasisError):
            tax_basis_presentation(Decimal("1"), [{"label": "x", "amount": 1.0, "source": "s"}])

    def test_management_income_must_be_decimal(self):
        with self.assertRaises(TaxBasisError):
            tax_basis_presentation(1000.0, [])
