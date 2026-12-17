import unittest
from decimal import Decimal

from aera.funds import FundDefinition, FundError, donor_restricted_report, reconcile_governmental_funds

GEN = FundDefinition("GEN", "General", "unrestricted")
GRANT = FundDefinition("GRT", "Synthetic grant", "temporarily_restricted")
ENDOW = FundDefinition("END", "Synthetic endowment", "permanently_restricted")
FUNDS = (GEN, GRANT, ENDOW)


class ModifiedAccrualReconciliationTests(unittest.TestCase):
    def test_governmental_fund_sum_plus_reconciling_items_equals_government_wide_total(self):
        result = reconcile_governmental_funds(
            FUNDS, governmental=("GEN", "GRT"),
            fund_totals={"GEN": Decimal("100.00"), "GRT": Decimal("40.00"), "END": Decimal("900.00")},
            government_wide_total=Decimal("150.00"),
            reconciling_items={"capital_assets_net": Decimal("12.00"), "long_term_debt": Decimal("-2.00")},
        )
        self.assertEqual(result.governmental_total, Decimal("140.00"))
        self.assertEqual(result.difference, Decimal("0.00"))
        self.assertTrue(result.ties)

    def test_unexplained_difference_is_reported_not_plugged(self):
        result = reconcile_governmental_funds(
            FUNDS, governmental=("GEN",), fund_totals={"GEN": Decimal("100.00")},
            government_wide_total=Decimal("105.00"), reconciling_items={})
        self.assertFalse(result.ties)
        self.assertEqual(result.difference, Decimal("5.00"))

    def test_unknown_governmental_fund_id_is_rejected(self):
        with self.assertRaises(FundError):
            reconcile_governmental_funds(FUNDS, governmental=("XXX",), fund_totals={},
                                         government_wide_total=Decimal("0"), reconciling_items={})


class DonorRestrictedReportTests(unittest.TestCase):
    def test_gifts_group_by_restriction_and_donor(self):
        gifts = (
            ("D1", "GRT", Decimal("500.00")),
            ("D1", "END", Decimal("1000.00")),
            ("D2", "GRT", Decimal("250.25")),
            ("D2", "GEN", Decimal("75.00")),
        )
        report = donor_restricted_report(FUNDS, gifts)
        self.assertEqual(report["by_restriction"]["temporarily_restricted"], Decimal("750.25"))
        self.assertEqual(report["by_restriction"]["permanently_restricted"], Decimal("1000.00"))
        self.assertEqual(report["by_donor"]["D1"], Decimal("1500.00"))
        self.assertEqual(report["by_donor"]["D2"], Decimal("325.25"))
        self.assertEqual(report["total"], Decimal("1825.25"))

    def test_gift_to_unknown_fund_is_rejected(self):
        with self.assertRaises(FundError):
            donor_restricted_report(FUNDS, (("D1", "XXX", Decimal("1.00")),))

    def test_float_gift_is_rejected(self):
        with self.assertRaises(FundError):
            donor_restricted_report(FUNDS, (("D1", "GRT", 1.0),))


if __name__ == "__main__":
    unittest.main()
