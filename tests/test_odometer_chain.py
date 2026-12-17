import unittest
from decimal import Decimal as D

from aera.mileage import Trip, check_odometer_chain


def t(date, start, end, vehicle="V1", purpose="business"):
    return Trip(vehicle, date, D(end - start), purpose, start, end)


class OdometerChainTests(unittest.TestCase):
    def test_contiguous_trips_have_no_issues(self):
        trips = [t("2026-01-01", 1000, 1010), t("2026-01-02", 1010, 1030)]
        self.assertEqual(check_odometer_chain(trips), [])

    def test_gap_between_trips_is_reported_with_its_size(self):
        issues = check_odometer_chain([t("2026-01-01", 1000, 1010), t("2026-01-02", 1015, 1030)])
        self.assertEqual([(i.kind, i.miles) for i in issues], [("gap", D("5"))])

    def test_overlap_is_reported(self):
        issues = check_odometer_chain([t("2026-01-01", 1000, 1020), t("2026-01-02", 1010, 1030)])
        self.assertEqual([i.kind for i in issues], ["overlap"])

    def test_trip_miles_must_match_its_own_odometer_readings(self):
        bad = Trip("V1", "2026-01-01", D("99"), "business", 1000, 1010)
        self.assertEqual([i.kind for i in check_odometer_chain([bad])], ["distance_mismatch"])

    def test_vehicles_are_checked_independently(self):
        trips = [t("2026-01-01", 1000, 1010, "V1"), t("2026-01-01", 5000, 5010, "V2"),
                 t("2026-01-02", 1010, 1020, "V1")]
        self.assertEqual(check_odometer_chain(trips), [])

    def test_input_order_does_not_matter(self):
        trips = [t("2026-01-02", 1010, 1030), t("2026-01-01", 1000, 1010)]
        self.assertEqual(check_odometer_chain(trips), [])


if __name__ == "__main__":
    unittest.main()
