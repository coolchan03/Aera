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

    def test_report_net_income_feeds_the_draft_with_caller_adjustments_and_estimates(self):
        from aera import reports
        from aera.reports import Split
        from aera.tax_basis import tax_basis_with_estimates
        splits = [
            Split("t1:0", "t1", "2026-03-01", "bank", Decimal("1200.00")),
            Split("t1:1", "t1", "2026-03-01", "sales", Decimal("-1200.00")),
            Split("t2:0", "t2", "2026-03-02", "rent", Decimal("200.00")),
            Split("t2:1", "t2", "2026-03-02", "bank", Decimal("-200.00")),
        ]
        pnl = reports.profit_and_loss(splits, {"bank": "ASSET", "sales": "INCOME", "rent": "EXPENSE"},
                                      "2026-01-01", "2026-12-31", 0)
        result = tax_basis_with_estimates(
            pnl.net_income, 2026, [Decimal("50000")],
            caller_adjustments=[{"label": "Meals limitation (caller input)",
                                 "amount": Decimal("12.50"), "source": "worksheet B"}])
        self.assertEqual(pnl.net_income, Decimal("1000.00"))
        self.assertEqual(result["management_income"], Decimal("1000.00"))
        self.assertEqual(result["tax_adjusted_income"], Decimal("1000.00") + Decimal("12.50") - Decimal("4245"))
        self.assertTrue(result["draft"])
        self.assertIn("Meals limitation (caller input)", [line["label"] for line in result["lines"]])
