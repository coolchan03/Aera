"""Saved vehicles and mileage trips (records group "vehicles"). Synthetic data only."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera import vehicle_store
from aera.company import CompanyService
from aera.company_records import load_state, update_group
from aera.records_store import decode_records, encode_records
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine
from aera.vehicle_store import VehicleStoreError


class VehicleStoreTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        CompanyService(DemoEngine()).create(self.path, name="Synthetic Vehicles")
        self.store = CompanyStore(self.path)

    def _vehicle(self, name="Synthetic Car", **extra):
        fields = {"name": name, "description": "Synthetic vehicle for tests"}
        fields.update(extra)
        return vehicle_store.save_vehicle(self.store, fields)

    def _trip(self, vehicle_id, miles="100", purpose="business", day="2026-03-02", **extra):
        fields = {"vehicle_id": vehicle_id, "date": day, "purpose": purpose, "miles": miles,
                  "description": "Synthetic trip"}
        fields.update(extra)
        return vehicle_store.add_trip(self.store, fields)

    def test_no_saved_group_is_empty(self):
        self.assertEqual(vehicle_store.list_vehicles(self.store), [])
        self.assertEqual(vehicle_store.list_trips(self.store), [])
        self.assertNotIn("vehicles", load_state(self.store))

    def test_vehicle_save_edit_and_name_required(self):
        with self.assertRaises(VehicleStoreError):
            vehicle_store.save_vehicle(self.store, {"name": "  "})
        with self.assertRaises(VehicleStoreError):
            vehicle_store.save_vehicle(self.store, {"name": "Car", "colour": "red"})
        vehicle = self._vehicle()
        self.assertTrue(vehicle["active"])
        updated = vehicle_store.save_vehicle(self.store, {"name": "Synthetic Van", "description": "",
                                                          "active": False},
                                             vehicle_id=vehicle["vehicle_id"])
        self.assertEqual((updated["name"], updated["active"]), ("Synthetic Van", False))
        self.assertEqual(len(vehicle_store.list_vehicles(self.store)), 1)
        with self.assertRaises(VehicleStoreError):
            vehicle_store.save_vehicle(self.store, {"name": "X"}, vehicle_id="missing")

    def test_delete_vehicle_refuses_when_it_has_trips(self):
        vehicle = self._vehicle()
        self._trip(vehicle["vehicle_id"])
        with self.assertRaises(VehicleStoreError):
            vehicle_store.delete_vehicle(self.store, vehicle["vehicle_id"])
        other = self._vehicle("Synthetic Spare")
        removed = vehicle_store.delete_vehicle(self.store, other["vehicle_id"])
        self.assertEqual(removed["vehicle_id"], other["vehicle_id"])
        self.assertEqual([v["vehicle_id"] for v in vehicle_store.list_vehicles(self.store)],
                         [vehicle["vehicle_id"]])
        with self.assertRaises(VehicleStoreError):
            vehicle_store.delete_vehicle(self.store, "missing")

    def test_trip_validation(self):
        vehicle = self._vehicle()
        vid = vehicle["vehicle_id"]
        with self.assertRaises(VehicleStoreError):
            self._trip("missing")
        with self.assertRaises(VehicleStoreError):
            self._trip(vid, purpose="holiday")
        with self.assertRaises(VehicleStoreError):
            self._trip(vid, miles="0")
        with self.assertRaises(VehicleStoreError):
            self._trip(vid, miles="-5")
        with self.assertRaises(VehicleStoreError):
            self._trip(vid, miles="1.234")
        with self.assertRaises(VehicleStoreError):
            self._trip(vid, miles="100001")
        with self.assertRaises(VehicleStoreError):
            self._trip(vid, day="2026-02-31")
        with self.assertRaises(VehicleStoreError):
            self._trip(vid, description="")

    def test_odometer_rules(self):
        vehicle = self._vehicle()
        vid = vehicle["vehicle_id"]
        trip = self._trip(vid, miles="10", odometer_start="1000", odometer_end="1010")
        self.assertEqual((trip["odometer_start"], trip["odometer_end"]), ("1000", "1010"))
        # Only one reading is allowed (no comparison).
        self._trip(vid, miles="5", odometer_start="1010", odometer_end="")
        # End must be after start.
        with self.assertRaises(VehicleStoreError):
            self._trip(vid, miles="10", odometer_start="1010", odometer_end="1010")
        # Distance must agree with miles within 0.5.
        self._trip(vid, miles="10.5", odometer_start="200", odometer_end="210")
        with self.assertRaises(VehicleStoreError):
            self._trip(vid, miles="10.4", odometer_start="300", odometer_end="311")
        # Readings must be whole numbers.
        with self.assertRaises(VehicleStoreError):
            self._trip(vid, miles="10", odometer_start="10.5", odometer_end="20.5")

    def test_codec_round_trip_and_damaged_data_refused(self):
        vehicle = self._vehicle()
        self._trip(vehicle["vehicle_id"], miles="12.5", odometer_start="1", odometer_end="13")
        state = load_state(self.store)
        text = encode_records(state)
        self.assertEqual(decode_records(text)["vehicles"], state["vehicles"])
        self.assertEqual(encode_records(decode_records(text)), text)

        def save_bad(bad):
            update_group(self.store, "vehicles", dict, lambda _old: (bad, None))

        save_bad({"vehicles": [], "trips": []})
        for bad in ({"vehicles": {}}, {"vehicles": [], "trips": [], "extra": 1},
                    {"vehicles": [{"vehicle_id": "v1", "name": "Car", "description": "", "active": "yes"}],
                     "trips": []},
                    {"vehicles": [{"vehicle_id": "v1", "name": "Car", "description": "", "active": True}],
                     "trips": [{"trip_id": "t1", "vehicle_id": "v1", "date": "2026-03-02", "purpose": "holiday",
                                "miles": "5", "description": "x", "odometer_start": "", "odometer_end": ""}]}):
            save_bad(bad)
            with self.assertRaises(VehicleStoreError):
                vehicle_store.list_trips(self.store)

    def test_totals_by_purpose_vehicle_and_year(self):
        one = self._vehicle("Synthetic Car")["vehicle_id"]
        two = self._vehicle("Synthetic Van")["vehicle_id"]
        self._trip(one, miles="120.5", purpose="business", day="2026-01-10")
        self._trip(one, miles="50", purpose="personal", day="2026-02-10")
        self._trip(one, miles="29.5", purpose="commuting", day="2025-12-10")
        self._trip(two, miles="40", purpose="business", day="2026-02-15")
        trips = vehicle_store.list_trips(self.store)
        totals = vehicle_store.trip_totals(trips)
        self.assertEqual(totals, {"business": D("160.5"), "personal": D("50"), "commuting": D("29.5"),
                                  "other": D("0"), "total": D("240")})
        self.assertEqual(vehicle_store.trip_totals(trips, one)["total"], D("200"))
        self.assertEqual(vehicle_store.trip_totals(trips, one, 2026), {"business": D("120.5"),
                                                                      "personal": D("50"), "commuting": D("0"),
                                                                      "other": D("0"), "total": D("170.5")})
        self.assertEqual(len(vehicle_store.list_trips(self.store, one, 2026)), 2)
        with self.assertRaises(VehicleStoreError):
            vehicle_store.trip_totals(trips, one, 26)

    def test_business_use_percent(self):
        vid = self._vehicle()["vehicle_id"]
        self.assertEqual(vehicle_store.business_use_percent(vehicle_store.list_trips(self.store), vid, 2026), None)
        self._trip(vid, miles="125.5", purpose="business", day="2026-03-01")
        self._trip(vid, miles="74.5", purpose="personal", day="2026-03-02")
        trips = vehicle_store.list_trips(self.store)
        self.assertEqual(vehicle_store.business_use_percent(trips, vid, 2026), D("62.75"))

    def test_year_summary_deduction_rules(self):
        vid = self._vehicle()["vehicle_id"]
        self._trip(vid, miles="125.5", purpose="business", day="2026-03-01")
        self._trip(vid, miles="74.5", purpose="personal", day="2026-03-02")
        no_rate = vehicle_store.year_summary(self.store, vid, 2026)
        self.assertIsNone(no_rate["deduction"])
        self.assertIn("No rate", no_rate["deduction_reason"])
        self.assertEqual(no_rate["business_use_percent"], D("62.75"))
        with self.assertRaises(VehicleStoreError):
            vehicle_store.year_summary(self.store, vid, 2026, rate="0.67", rate_source="")
        with self.assertRaises(VehicleStoreError):
            vehicle_store.year_summary(self.store, vid, 2026, rate="0.67", rate_source="   ")
        summary = vehicle_store.year_summary(self.store, vid, 2026, rate="0.67",
                                             rate_source="Synthetic rate sheet 2026")
        self.assertEqual(summary["deduction"], "84.09")  # 125.5 * 0.67 = 84.085 rounded half up
        self.assertEqual(summary["rate_source"], "Synthetic rate sheet 2026")
        self.assertEqual(summary["totals"]["total"], D("200"))
        self.assertEqual(summary["business_use_percent"], D("62.75"))
        with self.assertRaises(VehicleStoreError):
            vehicle_store.year_summary(self.store, vid, 2026, rate="-1", rate_source="x")
        with self.assertRaises(VehicleStoreError):
            vehicle_store.year_summary(self.store, vid, 2026, rate="11", rate_source="x")
        with self.assertRaises(VehicleStoreError):
            vehicle_store.year_summary(self.store, vid, 2026, rate="0.12345", rate_source="x")
        with self.assertRaises(VehicleStoreError):
            vehicle_store.year_summary(self.store, "missing", 2026)
        with self.assertRaises(VehicleStoreError):
            vehicle_store.year_summary(self.store, vid, "2026")
        empty = vehicle_store.year_summary(self.store, vid, 2025, rate="0.50", rate_source="s")
        self.assertEqual(empty["deduction"], "0.00")
        self.assertIsNone(empty["business_use_percent"])

    def test_delete_trip(self):
        vid = self._vehicle()["vehicle_id"]
        trip = self._trip(vid)
        removed = vehicle_store.delete_trip(self.store, trip["trip_id"])
        self.assertEqual(removed["trip_id"], trip["trip_id"])
        self.assertEqual(vehicle_store.list_trips(self.store), [])
        with self.assertRaises(VehicleStoreError):
            vehicle_store.delete_trip(self.store, trip["trip_id"])


if __name__ == "__main__":
    unittest.main()
