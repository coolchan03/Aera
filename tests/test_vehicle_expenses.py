"""Saved vehicle expenses, claims, double-count refusal and annual evidence."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera import vehicle_store
from aera.company import CompanyService
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine
from aera.vehicle_store import VehicleStoreError


class VehicleExpenseTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        CompanyService(DemoEngine()).create(self.path, name="Synthetic Vehicles")
        self.store = CompanyStore(self.path)
        self.vid = vehicle_store.save_vehicle(self.store, {"name": "Synthetic Car"})["vehicle_id"]

    def _trip(self, miles="100", purpose="business", day="2026-03-02", **extra):
        fields = {"vehicle_id": self.vid, "date": day, "purpose": purpose, "miles": miles,
                  "description": "Synthetic trip"}
        fields.update(extra)
        return vehicle_store.add_trip(self.store, fields)

    def _expense(self, amount="100.00", category="fuel", day="2026-03-03", **extra):
        fields = {"vehicle_id": self.vid, "date": day, "category": category, "amount": amount,
                  "description": "Synthetic fuel receipt", "source": "Synthetic receipt 1"}
        fields.update(extra)
        return vehicle_store.add_expense(self.store, fields)

    def test_saved_expenses_list_total_and_delete(self):
        first = self._expense()
        self._expense("250.00", "repairs", day="2026-04-01")
        self.assertEqual(first["amount"], D("100.00"))
        self.assertEqual(vehicle_store.expense_total(self.store, self.vid, 2026), D("350.00"))
        self.assertEqual(vehicle_store.expense_total(self.store, self.vid, 2025), D("0.00"))
        self.assertEqual(len(vehicle_store.list_expenses(self.store, self.vid, 2026)), 2)
        removed = vehicle_store.delete_expense(self.store, first["expense_id"])
        self.assertEqual(removed["expense_id"], first["expense_id"])
        self.assertEqual(vehicle_store.expense_total(self.store, self.vid, 2026), D("250.00"))
        for bad in ({"amount": "0"}, {"amount": "1.234"}, {"category": "snacks"},
                    {"date": "2026-02-31"}, {"source": ""}, {"description": ""}):
            with self.subTest(bad=bad), self.assertRaises(VehicleStoreError):
                self._expense(**bad)

    def test_mileage_claim_is_saved_with_evidence_and_blocks_actual_claim(self):
        self._trip("125.5", "business", "2026-03-01", odometer_start="1000", odometer_end="1125")
        # Add a contiguous personal trip in the same year so the odometer chain is complete.
        self._trip("74.5", "personal", "2026-03-02", odometer_start="1125", odometer_end="1200")
        claim = vehicle_store.save_claim(
            self.store, self.vid, 2026, "mileage", rate="0.67",
            rate_source="Synthetic rate sheet 2026", source="Synthetic mileage log",
            odometer_start="1000", odometer_end="1200")
        self.assertEqual(claim["method"], "mileage")
        self.assertEqual(claim["amount"], D("84.09"))
        self.assertEqual(claim["business_use_percent"], D("62.75"))
        self.assertEqual(len(claim["evidence_trip_ids"]), 2)
        self.assertEqual(claim["odometer_start"], "1000")
        self.assertEqual(claim["odometer_end"], "1200")
        self.assertEqual(vehicle_store.get_claim(self.store, self.vid, 2026)["amount"], D("84.09"))
        self._expense("1000.00")
        with self.assertRaises(VehicleStoreError) as ctx:
            vehicle_store.save_claim(self.store, self.vid, 2026, "actual", source="Receipts")
        self.assertIn("cannot both apply", str(ctx.exception))
        summary = vehicle_store.year_summary(self.store, self.vid, 2026)
        self.assertEqual(summary["deduction_method"], "mileage")
        self.assertEqual(summary["deduction"], "84.09")
        self.assertEqual(summary["expense_total"], "1000.00")
        self.assertEqual(summary["actual_deduction"], "627.50")
        self.assertEqual(summary["saved_claim"]["amount"], D("84.09"))
        # A saved claim protects its supporting trips.
        trip_id = claim["evidence_trip_ids"][0]
        with self.assertRaises(VehicleStoreError):
            vehicle_store.delete_trip(self.store, trip_id)

    def test_actual_claim_uses_saved_expenses_and_blocks_mileage(self):
        self._trip("100", "business", "2026-03-01")
        self._trip("100", "personal", "2026-03-02")
        self._expense("1000.00")
        claim = vehicle_store.save_claim(self.store, self.vid, 2026, "actual",
                                         source="Synthetic receipt binder")
        self.assertEqual(claim["amount"], D("500.00"))
        self.assertEqual(claim["rate"], None)
        self.assertEqual(claim["expense_total"], D("1000.00"))
        with self.assertRaises(VehicleStoreError) as ctx:
            vehicle_store.save_claim(self.store, self.vid, 2026, "mileage", rate="0.67",
                                     rate_source="Synthetic rate sheet 2026", source="Log")
        self.assertIn("cannot both apply", str(ctx.exception))
        expense = vehicle_store.list_expenses(self.store)[0]
        with self.assertRaises(VehicleStoreError):
            vehicle_store.delete_expense(self.store, expense["expense_id"])
        csv_text = vehicle_store.annual_vehicle_csv(self.store, self.vid, 2026)
        self.assertIn("actual", csv_text)
        self.assertIn("500.00", csv_text)
        self.assertIn("Synthetic receipt binder", csv_text)

    def test_claim_refusals_and_odometer_reconciliation(self):
        self._trip("100", "business", "2026-03-01")
        for call, text in (
                (dict(method="other", source="s"), "method"),
                (dict(method="mileage", rate="0.67", rate_source="", source="s"), "rate needs its source"),
                (dict(method="mileage", rate=None, rate_source="sheet", source="s"), "needs a rate"),
                (dict(method="actual", source="s"), "needs saved vehicle expenses"),
                (dict(method="mileage", rate="0.67", rate_source="sheet", source="s",
                      odometer_start="1000", odometer_end="1101"), "do not reconcile"),
                (dict(method="mileage", rate="0.67", rate_source="sheet", source="s",
                      odometer_start="1000"), "both year odometer")):
            with self.subTest(call=call), self.assertRaises(VehicleStoreError) as ctx:
                vehicle_store.save_claim(self.store, self.vid, 2026, **call)
            self.assertIn(text, str(ctx.exception))
        with self.assertRaises(VehicleStoreError):
            vehicle_store.save_claim(self.store, self.vid, 2027, "mileage", rate="0.67",
                                     rate_source="sheet", source="s")
        self.assertIsNone(vehicle_store.get_claim(self.store, self.vid, 2026))

    def test_odometer_chain_gaps_are_reported_and_annual_csv_has_evidence(self):
        self._trip("10", "business", "2026-01-02", odometer_start="1000", odometer_end="1010")
        second = self._trip("10", "personal", "2026-01-03", odometer_start="1015", odometer_end="1025")
        issues = vehicle_store.odometer_chain_issues(self.store, self.vid, 2026)
        self.assertEqual([(i["kind"], i["miles"]) for i in issues], [("gap", "5")])
        summary = vehicle_store.year_summary(self.store, self.vid, 2026, rate="0.67",
                                             rate_source="Synthetic rate sheet 2026")
        self.assertEqual(summary["odometer_issues"][0]["kind"], "gap")
        self.assertIn(second["trip_id"], summary["evidence_trip_ids"])
        csv_text = vehicle_store.annual_vehicle_csv(self.store, self.vid, 2026, rate="0.67",
                                                    rate_source="Synthetic rate sheet 2026")
        self.assertIn("gap:5", csv_text)
        self.assertIn(second["trip_id"], csv_text)
        # Legacy two-key group still loads unchanged.
        from aera.company_records import load_state, update_group
        state = load_state(self.store)
        legacy = {"vehicles": state["vehicles"]["vehicles"], "trips": state["vehicles"]["trips"]}
        update_group(self.store, "vehicles", dict, lambda _old: (legacy, None))
        self.assertEqual(len(vehicle_store.list_trips(self.store)), 2)
        self.assertEqual(vehicle_store.list_expenses(self.store), [])


if __name__ == "__main__":
    unittest.main()
