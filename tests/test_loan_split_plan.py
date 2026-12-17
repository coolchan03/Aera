import unittest
from decimal import Decimal

from aera.loan_split_plan import SplitPlanError, SplitRecord, plan_import_split
from aera.loans import amortization_schedule


class ImportSplitPlanTests(unittest.TestCase):
    def rows(self):
        return amortization_schedule(Decimal("1000.00"), Decimal("0.12"), 3)

    def test_suggested_split_follows_schedule_and_never_expenses_principal(self):
        rec = plan_import_split(self.rows(), 1, Decimal("0"), Decimal("0"), mode="suggested")
        self.assertEqual(rec.interest, self.rows()[0].interest)
        self.assertEqual(rec.principal, self.rows()[0].principal)
        self.assertEqual(rec.expense_principal, Decimal("0"))
        self.assertEqual(rec.mode, "suggested")
        self.assertEqual(rec.needs_approval, True)

    def test_manual_mode_is_recorded_and_must_sum_to_payment(self):
        r = self.rows()[0]
        rec = plan_import_split(self.rows(), 1, Decimal("0"), Decimal("0"), mode="manual",
                                manual=(r.interest, r.principal, Decimal("0"), Decimal("0")))
        self.assertEqual(rec.mode, "manual")
        with self.assertRaises(SplitPlanError):
            plan_import_split(self.rows(), 1, Decimal("0"), Decimal("0"), mode="manual",
                              manual=(Decimal("1.00"), Decimal("0"), Decimal("0"), Decimal("0")))

    def test_automatic_mode_is_flagged_and_unknown_mode_rejected(self):
        rec = plan_import_split(self.rows(), 1, Decimal("0"), Decimal("0"), mode="automatic")
        self.assertTrue(rec.needs_approval)
        with self.assertRaises(SplitPlanError):
            plan_import_split(self.rows(), 1, Decimal("0"), Decimal("0"), mode="guess")


if __name__ == "__main__":
    unittest.main()
