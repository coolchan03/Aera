import unittest
from decimal import Decimal

from aera.funds import (FundDefinition, FundError, FundLine, Reserve, fund_balances,
                        restriction_totals, reserve_check)

GENERAL = FundDefinition("GEN", "General fund", "unrestricted")
GRANT = FundDefinition("GRT", "Synthetic grant", "temporarily_restricted")
ENDOW = FundDefinition("END", "Synthetic endowment", "permanently_restricted")
FUNDS = (GENERAL, GRANT, ENDOW)


class FundBalanceTests(unittest.TestCase):
    def test_balances_sum_per_fund_and_tie_to_total(self):
        lines = (
            FundLine("GEN", Decimal("1000.00")),
            FundLine("GEN", Decimal("-250.25")),
            FundLine("GRT", Decimal("500.00")),
            FundLine("END", Decimal("10000.00")),
        )
        result = fund_balances(FUNDS, lines)
        self.assertEqual(result.by_fund, {"GEN": Decimal("749.75"), "GRT": Decimal("500.00"),
                                          "END": Decimal("10000.00")})
        self.assertEqual(result.total, Decimal("11249.75"))
        self.assertEqual(sum(result.by_fund.values(), Decimal("0")), result.total)

    def test_line_for_unknown_fund_is_rejected_not_absorbed(self):
        with self.assertRaises(FundError):
            fund_balances(FUNDS, (FundLine("XXX", Decimal("1.00")),))

    def test_float_amount_is_rejected(self):
        with self.assertRaises(FundError):
            fund_balances(FUNDS, (FundLine("GEN", 1.0),))

    def test_duplicate_fund_ids_and_unknown_restriction_are_rejected(self):
        with self.assertRaises(FundError):
            fund_balances((GENERAL, GENERAL), ())
        with self.assertRaises(FundError):
            FundDefinition("BAD", "Bad", "unknown_class")


class RestrictionReportingTests(unittest.TestCase):
    def test_totals_are_grouped_by_restriction_class(self):
        balances = fund_balances(FUNDS, (
            FundLine("GEN", Decimal("100.00")),
            FundLine("GRT", Decimal("50.00")),
            FundLine("END", Decimal("900.00")),
        ))
        totals = restriction_totals(FUNDS, balances)
        self.assertEqual(totals, {
            "unrestricted": Decimal("100.00"),
            "temporarily_restricted": Decimal("50.00"),
            "permanently_restricted": Decimal("900.00"),
        })


class ReserveTests(unittest.TestCase):
    def test_reserves_within_available_unrestricted_balance_pass(self):
        balances = fund_balances(FUNDS, (FundLine("GEN", Decimal("1000.00")),))
        reserves = (Reserve("R1", "GEN", Decimal("400.00"), "replacement reserve"),
                    Reserve("R2", "GEN", Decimal("300.00"), "operating reserve"))
        result = reserve_check(FUNDS, balances, reserves)
        self.assertTrue(result.ok)
        self.assertEqual(result.reserved_by_fund["GEN"], Decimal("700.00"))
        self.assertEqual(result.available_by_fund["GEN"], Decimal("300.00"))

    def test_reserve_exceeding_balance_is_reported_exactly(self):
        balances = fund_balances(FUNDS, (FundLine("GEN", Decimal("100.00")),))
        result = reserve_check(FUNDS, balances, (Reserve("R1", "GEN", Decimal("150.00"), "reserve"),))
        self.assertFalse(result.ok)
        self.assertEqual(result.shortfall_by_fund, {"GEN": Decimal("50.00")})

    def test_reserve_must_reference_known_fund_and_positive_amount(self):
        balances = fund_balances(FUNDS, ())
        with self.assertRaises(FundError):
            reserve_check(FUNDS, balances, (Reserve("R1", "XXX", Decimal("1.00"), "x"),))
        with self.assertRaises(FundError):
            Reserve("R2", "GEN", Decimal("0"), "x")
