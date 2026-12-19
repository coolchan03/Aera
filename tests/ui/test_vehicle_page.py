import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera.ui.shell import MainWindow
from aera.ui.vehicle_page import VehiclePage

APP = QApplication.instance() or QApplication([])


class VehiclePageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def _page(self):
        return VehiclePage(self.win)

    def test_no_company_message(self):
        page = self._page()
        self.assertIn("No company is open", page.notice.text())
        self.assertEqual(page.vehicle_table.rowCount(), 0)

    def test_add_vehicle_and_trips_then_summary(self):
        self.win.load_demo_company()
        page = self._page()
        self.assertTrue(page.status.text().startswith("[DEMO]"))
        vehicle = page.do_save_vehicle({"name": "Synthetic Car", "description": "Test car"})
        self.assertIsNotNone(vehicle)
        vid = vehicle["vehicle_id"]
        self.assertEqual(page.vehicle_table.rowCount(), 1)
        self.assertEqual(page.vehicle_table.item(0, 0).text(), "Synthetic Car")
        trip = page.do_add_trip({"vehicle_id": vid, "date": "2026-03-01", "purpose": "business",
                                 "miles": "125.5", "description": "Client visit",
                                 "odometer_start": "100", "odometer_end": "226"})
        self.assertIsNotNone(trip)
        page.do_add_trip({"vehicle_id": vid, "date": "2026-03-02", "purpose": "personal",
                          "miles": "74.5", "description": "Errand"})
        self.assertEqual(page.trip_table.rowCount(), 2)
        self.assertEqual(page.trip_table.item(0, 3).text(), "125.5")
        self.assertEqual(page.vehicle_table.item(0, 4).text(), "125.5")
        self.assertEqual(page.summary_vehicle.currentData(), vid)

        # No rate: no deduction and the reason is shown.
        summary = page.do_summary(vid, 2026)
        self.assertIsNotNone(summary)
        self.assertIsNone(summary["deduction"])
        self.assertIn("Deduction not shown", page.summary_label.text())
        self.assertIn("62.75%", page.summary_label.text())

        # Rate without a source is refused.
        self.assertIsNone(page.do_summary(vid, 2026, rate="0.67", rate_source=""))
        self.assertIn("needs its source", page.notice.text())

        # Rate with a source shows the deduction.
        summary = page.do_summary(vid, 2026, rate="0.67", rate_source="Synthetic rate sheet 2026")
        self.assertEqual(summary["deduction"], "84.09")
        self.assertIn("84.09", page.summary_label.text())
        self.assertIn("Synthetic rate sheet 2026", page.summary_label.text())

    def test_refusals_show_and_change_nothing(self):
        self.win.load_demo_company()
        page = self._page()
        self.assertIsNone(page.do_save_vehicle({"name": ""}))
        self.assertIn("not saved", page.notice.text())
        self.assertEqual(page.vehicle_table.rowCount(), 0)
        vehicle = page.do_save_vehicle({"name": "Synthetic Car"})
        page.do_add_trip({"vehicle_id": vehicle["vehicle_id"], "date": "2026-03-01", "purpose": "business",
                          "miles": "10", "description": "Trip"})
        self.assertIsNone(page.do_add_trip({"vehicle_id": vehicle["vehicle_id"], "date": "2026-03-01",
                                            "purpose": "business", "miles": "10", "description": "Trip",
                                            "odometer_start": "10", "odometer_end": "25"}))
        self.assertIn("do not agree", page.notice.text())
        self.assertEqual(page.trip_table.rowCount(), 1)
        self.assertIsNone(page.do_delete_vehicle(vehicle["vehicle_id"]))
        self.assertIn("cannot be deleted", page.notice.text())

    def test_edit_and_delete_trip_and_vehicle(self):
        self.win.load_demo_company()
        page = self._page()
        vehicle = page.do_save_vehicle({"name": "Synthetic Car", "description": "First"})
        vid = vehicle["vehicle_id"]
        updated = page.do_save_vehicle({"name": "Synthetic Van", "description": "", "active": False},
                                       vehicle_id=vid)
        self.assertEqual(updated["name"], "Synthetic Van")
        self.assertEqual(page.vehicle_table.item(0, 2).text(), "Inactive")
        trip = page.do_add_trip({"vehicle_id": vid, "date": "2026-03-01", "purpose": "business",
                                 "miles": "10", "description": "Trip"})
        self.assertIsNotNone(page.do_delete_trip(trip["trip_id"]))
        self.assertEqual(page.trip_table.rowCount(), 0)
        self.assertIsNotNone(page.do_delete_vehicle(vid))
        self.assertEqual(page.vehicle_table.rowCount(), 0)


if __name__ == "__main__":
    unittest.main()
