import unittest
from decimal import Decimal as D

from aera.funds import FundLedger, FundError


def ledger():
    return FundLedger().receive("Scholarship", D("1000.00"), restricted=True, source="Donor A gift",
                                restriction="Scholarships only").receive("General", D("500.00"), restricted=False,
                                                                       source="Unrestricted gift")


class FundTests(unittest.TestCase):
    def test_balances_are_tracked_per_fund_with_restriction_class(self):
        l = ledger()
        self.assertEqual(l.balance("Scholarship"), D("1000.00"))
        self.assertTrue(l.is_restricted("Scholarship"))
        self.assertEqual(l.total(restricted=True), D("1000.00"))
        self.assertEqual(l.total(restricted=False), D("500.00"))

    def test_release_moves_restricted_to_unrestricted_and_totals_are_conserved(self):
        l = ledger().release("Scholarship", "General", D("300.00"), purpose="Scholarship paid", approved_by="board")
        self.assertEqual(l.balance("Scholarship"), D("700.00"))
        self.assertEqual(l.balance("General"), D("800.00"))
        self.assertEqual(l.total(restricted=True) + l.total(restricted=False), D("1500.00"))

    def test_release_cannot_exceed_the_restricted_balance(self):
        with self.assertRaises(FundError):
            ledger().release("Scholarship", "General", D("1000.01"), purpose="x", approved_by="board")

    def test_release_requires_purpose_and_approver(self):
        with self.assertRaises(FundError):
            ledger().release("Scholarship", "General", D("1.00"), purpose="", approved_by="board")
        with self.assertRaises(FundError):
            ledger().release("Scholarship", "General", D("1.00"), purpose="x", approved_by="")

    def test_release_must_be_from_restricted_to_unrestricted(self):
        with self.assertRaises(FundError):
            ledger().release("General", "Scholarship", D("1.00"), purpose="x", approved_by="board")

    def test_restricted_fund_requires_a_stated_restriction(self):
        with self.assertRaises(FundError):
            FundLedger().receive("X", D("1.00"), restricted=True, source="s", restriction="")

    def test_history_retains_every_movement_with_source(self):
        l = ledger().release("Scholarship", "General", D("300.00"), purpose="Scholarship paid", approved_by="board")
        self.assertEqual([m.kind for m in l.history], ["receipt", "receipt", "release"])
        self.assertEqual(l.history[0].source, "Donor A gift")

    def test_float_and_non_positive_amounts_are_rejected(self):
        for bad in (1.0, D("0"), D("-5")):
            with self.subTest(amount=bad), self.assertRaises(FundError):
                FundLedger().receive("X", bad, restricted=False, source="s")


if __name__ == "__main__":
    unittest.main()
