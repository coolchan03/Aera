import unittest
from decimal import Decimal

from aera.deduction_guard import DeductionGuardError, DeductionLedger, classify_trips


class DoubleCountGuardTests(unittest.TestCase):
    def test_mileage_and_actual_expense_cannot_both_be_claimed_for_one_vehicle_year(self):
        ledger = DeductionLedger().claim("V1", 2026, "mileage", Decimal("20.00"), "Synthetic rate source")
        with self.assertRaises(DeductionGuardError):
            ledger.claim("V1", 2026, "actual", Decimal("150.00"), "Synthetic expense ledger")

    def test_same_method_twice_is_rejected(self):
        ledger = DeductionLedger().claim("V1", 2026, "actual", Decimal("150.00"), "src")
        with self.assertRaises(DeductionGuardError):
            ledger.claim("V1", 2026, "actual", Decimal("10.00"), "src")

    def test_other_year_or_vehicle_is_independent(self):
        ledger = DeductionLedger().claim("V1", 2026, "mileage", Decimal("20.00"), "src")
        ledger = ledger.claim("V1", 2027, "actual", Decimal("5.00"), "src")
        ledger = ledger.claim("V2", 2026, "actual", Decimal("5.00"), "src")
        self.assertEqual(len(ledger.claims), 3)

    def test_ledger_is_immutable_and_requires_source_and_exact_amount(self):
        base = DeductionLedger()
        base.claim("V1", 2026, "mileage", Decimal("1"), "src")
        self.assertEqual(base.claims, ())
        with self.assertRaises(DeductionGuardError):
            base.claim("V1", 2026, "mileage", Decimal("1"), "")
        with self.assertRaises(DeductionGuardError):
            base.claim("V1", 2026, "mileage", 1.0, "src")


class ClassificationTests(unittest.TestCase):
    def test_purpose_totals_cover_every_trip_and_reject_unknown_purpose(self):
        trips = (("business", Decimal("40")), ("commuting", Decimal("12")),
                 ("personal", Decimal("8")), ("other", Decimal("5")))
        totals = classify_trips(trips)
        self.assertEqual(totals, {"business": Decimal("40"), "commuting": Decimal("12"),
                                  "personal": Decimal("8"), "other": Decimal("5")})
        with self.assertRaises(DeductionGuardError):
            classify_trips((("pleasure", Decimal("1")),))

    def test_commuting_is_never_counted_as_business(self):
        totals = classify_trips((("commuting", Decimal("100")),))
        self.assertEqual(totals["business"], Decimal("0"))


if __name__ == "__main__":
    unittest.main()
