import unittest
from decimal import Decimal

from aera.funds import FundDefinition, FundError, FundLine
from aera.fund_groups import hoa_period_close, nonprofit_report
from aera.hoa import OwnerLedger

D = Decimal
FUNDS = (
    FundDefinition("OPS", "Operating", "unrestricted"),
    FundDefinition("RES", "Replacement reserve", "unrestricted"),
    FundDefinition("GRT", "Synthetic grant", "temporarily_restricted"),
    FundDefinition("END", "Synthetic endowment", "permanently_restricted"),
)


def ledger():
    ledger = OwnerLedger()
    ledger = ledger.assess("U1", "2026-Q1", D("300.00"), "A-1")
    ledger = ledger.assess("U2", "2026-Q1", D("200.00"), "A-2")
    ledger = ledger.pay("U1", D("300.00"), "2026-02-01", "P-1")
    return ledger


class HoaPeriodCloseTests(unittest.TestCase):
    def test_owner_balances_reserve_contribution_and_reserve_balance_end_to_end(self):
        report = hoa_period_close(ledger(), "2026-Q1", FUNDS, "RES", reserve_share=D("0.25"),
                                  reserve_spending=D("20.00"))
        self.assertEqual(report["owner_balances"], {"U1": D("0.00"), "U2": D("200.00")})
        self.assertEqual(report["total_receivable"], D("200.00"))
        self.assertEqual(report["reserve_contributions"], D("125.00"))
        self.assertEqual(report["reserve_balance"], D("105.00"))
        self.assertTrue(report["reserve_ok"])

    def test_reserve_overspending_is_flagged_not_repaired(self):
        report = hoa_period_close(ledger(), "2026-Q1", FUNDS, "RES", reserve_share=D("0.25"),
                                  reserve_spending=D("200.00"))
        self.assertFalse(report["reserve_ok"])
        self.assertEqual(report["reserve_balance"], D("-75.00"))

    def test_unknown_reserve_fund_is_rejected(self):
        with self.assertRaises(FundError):
            hoa_period_close(ledger(), "2026-Q1", FUNDS, "NOPE", reserve_share=D("0.25"),
                             reserve_spending=D("0"))

    def test_reserve_share_must_be_a_fraction_between_0_and_1(self):
        with self.assertRaises(FundError):
            hoa_period_close(ledger(), "2026-Q1", FUNDS, "RES", reserve_share=D("1.5"),
                             reserve_spending=D("0"))


class NonprofitReportTests(unittest.TestCase):
    def test_one_definition_set_drives_fund_restriction_donor_and_reserve_reports(self):
        lines = (FundLine("OPS", D("1000.00")), FundLine("OPS", D("-200.00")),
                 FundLine("GRT", D("500.00")), FundLine("END", D("2500.00")))
        gifts = (("D1", "GRT", D("500.00")), ("D2", "END", D("2500.00")), ("D2", "OPS", D("50.00")))
        report = nonprofit_report(FUNDS, lines, gifts)
        self.assertEqual(report["by_fund"]["OPS"], D("800.00"))
        self.assertEqual(report["by_restriction"]["temporarily_restricted"], D("500.00"))
        self.assertEqual(report["by_restriction"]["permanently_restricted"], D("2500.00"))
        self.assertEqual(report["by_donor"]["D2"], D("2550.00"))
        self.assertEqual(report["total_fund_balance"], sum(report["by_fund"].values(), D("0")))

    def test_gift_or_line_outside_the_definition_set_is_rejected(self):
        with self.assertRaises(FundError):
            nonprofit_report(FUNDS, (), (("D1", "XXX", D("1.00")),))
        with self.assertRaises(FundError):
            nonprofit_report(FUNDS, (FundLine("XXX", D("1.00")),), ())


if __name__ == "__main__":
    unittest.main()
