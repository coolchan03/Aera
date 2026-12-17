import unittest
from decimal import Decimal

from aera.tax_depreciation import MISSING, TaxDepreciationError, TaxDepreciationRule, tax_ready_report


class TaxDepreciationDraftTests(unittest.TestCase):
    def test_rule_values_not_sourced_remain_missing(self):
        rule = TaxDepreciationRule("ZZ", 2026, method=MISSING, rate=MISSING,
                                   source="Synthetic placeholder: no sourced rule")
        self.assertIs(rule.rate, MISSING)
        self.assertEqual(rule.missing_fields(), ("method", "rate"))

    def test_report_cites_source_on_every_line_and_flags_missing_values(self):
        lines = (
            {"asset_id": "A1", "jurisdiction": "ZZ", "year": 2026, "amount": Decimal("100.00"),
             "source": "Synthetic ledger row 4"},
            {"asset_id": "A2", "jurisdiction": "ZZ", "year": 2026, "amount": MISSING,
             "source": "Synthetic ledger row 9"},
        )
        report = tax_ready_report(lines)
        self.assertEqual(report["total"], Decimal("100.00"))
        self.assertEqual(report["lines"][0]["source"], "Synthetic ledger row 4")
        self.assertEqual(report["missing"], ("A2",))

    def test_line_without_source_is_rejected(self):
        with self.assertRaises(TaxDepreciationError):
            tax_ready_report(({"asset_id": "A1", "jurisdiction": "ZZ", "year": 2026,
                               "amount": Decimal("1"), "source": ""},))


if __name__ == "__main__":
    unittest.main()
