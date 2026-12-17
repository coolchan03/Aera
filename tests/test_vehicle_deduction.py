import unittest
from decimal import Decimal as D

from aera.mileage import VehicleYear, DeductionClaim, claim_deduction, MileageError


def vy():
    return VehicleYear("V1", 2026)


class DeductionTests(unittest.TestCase):
    def test_mileage_method_computes_from_business_miles_and_supplied_rate(self):
        c = claim_deduction(vy(), method="mileage", business_miles=D("1000"), rate=D("0.50"),
                            rate_source="user-supplied for 2026")
        self.assertEqual(c.amount, D("500.00"))
        self.assertEqual(c.method, "mileage")

    def test_actual_method_scales_expenses_by_business_use(self):
        c = claim_deduction(vy(), method="actual", total_expenses=D("2000.00"), business_use_pct=D("60"))
        self.assertEqual(c.amount, D("1200.00"))

    def test_claiming_both_methods_for_the_same_vehicle_year_is_rejected(self):
        first = claim_deduction(vy(), method="mileage", business_miles=D("10"), rate=D("0.5"), rate_source="s")
        with self.assertRaises(MileageError):
            claim_deduction(first.vehicle_year, method="actual", total_expenses=D("100"), business_use_pct=D("50"))

    def test_the_same_method_cannot_be_claimed_twice(self):
        first = claim_deduction(vy(), method="actual", total_expenses=D("100"), business_use_pct=D("50"))
        with self.assertRaises(MileageError):
            claim_deduction(first.vehicle_year, method="actual", total_expenses=D("100"), business_use_pct=D("50"))

    def test_a_different_vehicle_or_year_is_independent(self):
        first = claim_deduction(vy(), method="actual", total_expenses=D("100"), business_use_pct=D("50"))
        other_year = claim_deduction(VehicleYear("V1", 2027), method="mileage", business_miles=D("1"),
                                     rate=D("0.5"), rate_source="s")
        self.assertEqual(other_year.method, "mileage")
        self.assertEqual(first.method, "actual")

    def test_mileage_rate_requires_a_stated_source(self):
        with self.assertRaises(MileageError):
            claim_deduction(vy(), method="mileage", business_miles=D("10"), rate=D("0.5"), rate_source="")

    def test_unknown_method_and_bad_inputs_are_rejected(self):
        with self.assertRaises(MileageError):
            claim_deduction(vy(), method="other")
        with self.assertRaises(MileageError):
            claim_deduction(vy(), method="actual", total_expenses=D("100"), business_use_pct=D("101"))
        with self.assertRaises(MileageError):
            claim_deduction(vy(), method="mileage", business_miles=D("-1"), rate=D("0.5"), rate_source="s")


if __name__ == "__main__":
    unittest.main()
