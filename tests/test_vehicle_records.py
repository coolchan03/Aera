import json
import unittest
from decimal import Decimal

from aera.mileage import MileageError
from aera.vehicles import VehicleLog, annual_vehicle_report

RATE_SOURCE = "Synthetic rate table 2026 (test fixture only)"


def trip(tid, date, miles, purpose, start, end, vehicle="V1"):
    return {"trip_id": tid, "vehicle_id": vehicle, "trip_date": date, "miles": str(miles),
            "purpose": purpose, "odometer_start": start, "odometer_end": end}


class VehicleLogTests(unittest.TestCase):
    def log(self):
        log = VehicleLog()
        log = log.add_vehicle("V1", "Synthetic sedan")
        log = log.add_trip(trip("T1", "2026-01-05", 40, "business", 1000, 1040))
        log = log.add_trip(trip("T2", "2026-01-06", 10, "personal", 1040, 1050))
        return log

    def test_records_are_immutable_and_json_round_trip(self):
        log = self.log()
        text = log.to_json()
        json.loads(text)
        restored = VehicleLog.from_json(text)
        self.assertEqual(restored, log)
        self.assertEqual(len(VehicleLog().add_vehicle("V9", "x").vehicles), 1)

    def test_duplicate_trip_id_and_unknown_vehicle_are_rejected(self):
        log = self.log()
        with self.assertRaises(MileageError):
            log.add_trip(trip("T1", "2026-02-01", 5, "business", 1050, 1055))
        with self.assertRaises(MileageError):
            log.add_trip(trip("T3", "2026-02-01", 5, "business", 1050, 1055, vehicle="NOPE"))

    def test_float_miles_in_record_are_rejected(self):
        with self.assertRaises(MileageError):
            VehicleLog().add_vehicle("V1", "x").add_trip(
                {"trip_id": "T9", "vehicle_id": "V1", "trip_date": "2026-01-01", "miles": 5.0,
                 "purpose": "business", "odometer_start": 1, "odometer_end": 6})


class AnnualReportTests(unittest.TestCase):
    def test_report_reconciles_miles_to_caller_odometer_readings(self):
        log = VehicleLog().add_vehicle("V1", "Synthetic sedan")
        log = log.add_trip(trip("T1", "2026-01-05", 40, "business", 1000, 1040))
        log = log.add_trip(trip("T2", "2026-01-06", 10, "personal", 1040, 1050))
        report = annual_vehicle_report(log, "V1", 2026, odometer_start=Decimal("1000"),
                                       odometer_end=Decimal("1050"), rate=Decimal("0.50"),
                                       rate_source=RATE_SOURCE)
        self.assertEqual(report["business_miles"], Decimal("40"))
        self.assertEqual(report["business_use_pct"], Decimal("80.00"))
        self.assertEqual(report["mileage_amount"], Decimal("20.00"))
        self.assertEqual(report["rate_source"], RATE_SOURCE)
        self.assertEqual(report["evidence_trip_ids"], ("T1", "T2"))

    def test_unreconciled_odometer_is_rejected_not_adjusted(self):
        log = VehicleLog().add_vehicle("V1", "Synthetic sedan")
        log = log.add_trip(trip("T1", "2026-01-05", 40, "business", 1000, 1040))
        with self.assertRaises(MileageError):
            annual_vehicle_report(log, "V1", 2026, odometer_start=Decimal("1000"),
                                  odometer_end=Decimal("1100"), rate=Decimal("0.50"),
                                  rate_source=RATE_SOURCE)

    def test_missing_rate_source_is_rejected(self):
        log = VehicleLog().add_vehicle("V1", "Synthetic sedan").add_trip(
            trip("T1", "2026-01-05", 40, "business", 1000, 1040))
        with self.assertRaises(MileageError):
            annual_vehicle_report(log, "V1", 2026, odometer_start=Decimal("1000"),
                                  odometer_end=Decimal("1040"), rate=Decimal("0.50"), rate_source="")

    def test_other_years_are_excluded(self):
        log = VehicleLog().add_vehicle("V1", "Synthetic sedan")
        log = log.add_trip(trip("T1", "2025-12-31", 5, "business", 900, 905))
        log = log.add_trip(trip("T2", "2026-01-05", 40, "business", 1000, 1040))
        report = annual_vehicle_report(log, "V1", 2026, odometer_start=Decimal("1000"),
                                       odometer_end=Decimal("1040"), rate=Decimal("0.50"),
                                       rate_source=RATE_SOURCE)
        self.assertEqual(report["evidence_trip_ids"], ("T2",))


if __name__ == "__main__":
    unittest.main()
