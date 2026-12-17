import unittest
from decimal import Decimal as D

from aera.mileage import Trip, business_use_percentage, MileageError


def trip(miles, purpose, date="2026-03-01"):
    return Trip(vehicle_id="V1", trip_date=date, miles=D(miles), purpose=purpose, odometer_start=0, odometer_end=0)


class MileageTests(unittest.TestCase):
    def test_business_percentage_uses_business_miles_over_total_miles(self):
        trips = [trip("60", "business"), trip("20", "personal"), trip("20", "commuting")]
        self.assertEqual(business_use_percentage(trips, odometer_total=D("100")), D("60.00"))

    def test_commuting_is_not_business_use(self):
        self.assertEqual(business_use_percentage([trip("10", "commuting")], odometer_total=D("10")), D("0.00"))

    def test_unknown_purpose_is_rejected_not_defaulted(self):
        with self.assertRaises(MileageError):
            business_use_percentage([trip("10", "misc")], odometer_total=D("10"))

    def test_trip_miles_must_reconcile_to_odometer_total(self):
        with self.assertRaises(MileageError):
            business_use_percentage([trip("60", "business")], odometer_total=D("100"))

    def test_float_miles_are_rejected(self):
        with self.assertRaises(MileageError):
            Trip("V1", "2026-03-01", 10.5, "business", 0, 0)


if __name__ == "__main__":
    unittest.main()
