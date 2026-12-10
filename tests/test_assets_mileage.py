import unittest
from types import MappingProxyType
from datetime import date
from uuid import uuid4

from aera.assets_mileage import AssetRegister, MileageRegister, ValidationError


class AssetMileageTests(unittest.TestCase):
    def test_actual_expense_deductions_are_filtered_by_vehicle(self):
        register = MileageRegister()
        first, second = str(uuid4()), str(uuid4())
        register.record_actual_expense("fuel-1", date(2026, 5, 1), "75.50", "fuel",
                                       vehicle_id=first)
        register.record_actual_expense("fuel-2", date(2026, 5, 2), "20.00", "fuel",
                                       vehicle_id=second)
        result = register.deduction_summary(first, 2026, method="actual")
        self.assertEqual(result["amount"], "75.50")
        self.assertEqual(result["source_ids"], ("fuel-1",))

    def test_zero_identities_are_rejected(self):
        zero = "00000000-0000-0000-0000-000000000000"
        with self.assertRaises(ValidationError):
            AssetRegister().add_asset(
                asset_id=zero, acquisition_date=date(2026, 1, 1),
                placed_in_service_date=None, depreciable=False,
                classification_reason="land", cost="1", business_use_percent="100",
                source_record_ids=(),
            )
        with self.assertRaises(ValidationError):
            MileageRegister().record_trip(
                trip_id=zero, vehicle_id=str(uuid4()), trip_date=date(2026, 1, 1),
                purpose="business", distance="1", distance_unit="mile",
                business_purpose="Client visit", source_record_ids=(),
            )

    def test_asset_requires_valid_service_date_and_business_use(self):
        register = AssetRegister()
        asset = register.add_asset(
            asset_id=str(uuid4()), acquisition_date=date(2026, 1, 5),
            placed_in_service_date=date(2026, 1, 6), depreciable=True,
            classification_reason=None, cost="1200.00", business_use_percent="75.0",
            source_record_ids=("invoice-1",),
        )
        self.assertEqual(asset.business_use_percent, "75.0")
        with self.assertRaises(ValidationError):
            register.add_asset(
                asset_id=str(uuid4()), acquisition_date=date(2026, 1, 5),
                placed_in_service_date=date(2025, 12, 1), depreciable=True,
                classification_reason=None, cost="1", business_use_percent="101",
                source_record_ids=(),
            )

    def test_non_depreciable_asset_requires_classification_reason(self):
        with self.assertRaises(ValidationError):
            AssetRegister().add_asset(
                asset_id=str(uuid4()), acquisition_date=date(2026, 1, 5),
                placed_in_service_date=None, depreciable=False,
                classification_reason="", cost="1", business_use_percent="100",
                source_record_ids=(),
            )

    def test_mileage_rejects_duplicate_expense_source(self):
        register = MileageRegister()
        register.record_expense(" expense-1 ")
        with self.assertRaises(ValidationError):
            register.record_trip(
                trip_id=str(uuid4()), vehicle_id=str(uuid4()), trip_date=date(2026, 2, 1),
                purpose="business", distance="12.5", distance_unit="mile",
                business_purpose="Client visit", source_record_ids=("expense-1",),
            )

    def test_mileage_source_ids_must_be_nonempty_strings(self):
        register = MileageRegister()
        with self.assertRaises(ValidationError):
            register.record_expense(" ")
        with self.assertRaises(ValidationError):
            register.record_trip(
                trip_id=str(uuid4()), vehicle_id=str(uuid4()), trip_date=date(2026, 2, 1),
                purpose="business", distance="1", distance_unit="mile",
                business_purpose="Client visit", source_record_ids=("",),
            )

    def test_mileage_sources_cannot_be_reused_across_trips_or_within_one_trip(self):
        register = MileageRegister()
        vehicle = str(uuid4())
        trip_values = dict(vehicle_id=vehicle, trip_date=date(2026, 2, 1),
                           purpose="business", distance="1", distance_unit="mile",
                           business_purpose="Client visit", source_record_ids=("trip-source",))
        register.record_trip(trip_id=str(uuid4()), **trip_values)
        with self.assertRaises(ValidationError):
            register.record_trip(trip_id=str(uuid4()), **trip_values)
        with self.assertRaises(ValidationError):
            register.record_trip(trip_id=str(uuid4()), vehicle_id=vehicle,
                                 trip_date=date(2026, 2, 2), purpose="business", distance="1",
                                 distance_unit="mile", business_purpose="Client visit",
                                 source_record_ids=("duplicate", " duplicate "))

    def test_straight_line_book_depreciation_is_explicit(self):
        register = AssetRegister()
        asset = register.add_asset(
            asset_id=str(uuid4()), acquisition_date=date(2026, 1, 1),
            placed_in_service_date=date(2026, 1, 1), depreciable=True,
            classification_reason=None, cost="1200.00", business_use_percent="50",
            source_record_ids=(),
        )
        result = register.book_depreciation(asset.asset_id, date(2026, 12, 31), 12, "0.00")
        self.assertEqual(result["depreciation"], "1200.00")
        self.assertEqual(result["business_use_depreciation"], "600.00")
        with self.assertRaises(ValidationError):
            register.book_depreciation(asset.asset_id, date(2026, 12, 31), 12, "0.00")

    def test_depreciation_can_retain_source_evidence_and_history(self):
        register = AssetRegister()
        asset = register.add_asset(
            asset_id=str(uuid4()), acquisition_date=date(2026, 1, 1),
            placed_in_service_date=date(2026, 1, 1), depreciable=True,
            classification_reason=None, cost="1200.00", business_use_percent="100",
            source_record_ids=())
        result = register.book_depreciation(
            asset.asset_id, date(2026, 12, 31), 12, "0.00",
            source_record_ids=("depreciation-2026",))
        self.assertEqual(result["source_record_ids"], ("depreciation-2026",))
        self.assertEqual(register.depreciation_history[0]["source_record_ids"],
                         ("depreciation-2026",))
        with self.assertRaises(ValidationError):
            register.book_depreciation(
                asset.asset_id, date(2026, 12, 31), 12, "0.00",
                source_record_ids=("depreciation-2026",))

    def test_annual_mileage_summary_separates_purposes(self):
        register = MileageRegister()
        vehicle = str(uuid4())
        for purpose, distance, day, source in (("business", "10.0", 1, "trip-1"),
                                               ("personal", "5.0", 2, "trip-2")):
            register.record_trip(trip_id=str(uuid4()), vehicle_id=vehicle,
                                 trip_date=date(2026, 5, day), purpose=purpose,
                                 distance=distance, distance_unit="mile",
                                 business_purpose="Client visit" if purpose == "business" else "Personal",
                                 source_record_ids=(source,))
        summary = register.annual_summary(vehicle, 2026)
        self.assertEqual(summary["business_miles"], "10.0")
        self.assertEqual(summary["total_miles"], "15.0")
        self.assertEqual(summary["business_use_percent"], "66.67")
        self.assertEqual(summary["source_ids"], ("trip-1", "trip-2"))
        self.assertIsInstance(summary, MappingProxyType)
        with self.assertRaises(TypeError):
            summary["business_miles"] = "tampered"

    def test_kilometer_totals_are_unit_neutral_and_deduction_converts_to_miles(self):
        register = MileageRegister()
        vehicle = str(uuid4())
        trips = (("business", "160.9344", "km-business"),
                 ("personal", "80.4672", "km-personal"),
                 ("commuting", "32.18688", "km-commute"),
                 ("other", "16.09344", "km-other"))
        for index, (purpose, distance, source) in enumerate(trips, start=1):
            register.record_trip(trip_id=str(uuid4()), vehicle_id=vehicle,
                                 trip_date=date(2026, 6, index), purpose=purpose,
                                 distance=distance, distance_unit="kilometer",
                                 business_purpose="Work travel" if purpose == "business" else purpose,
                                 source_record_ids=(source,))
        summary = register.annual_summary(vehicle, 2026)
        self.assertEqual(summary["business_distance"], "160.9344")
        self.assertEqual(summary["total_distance"], "289.68192")
        self.assertEqual(summary["business_use_percent"], "55.56")
        self.assertNotIn("business_miles", summary)
        deduction = register.deduction_summary(vehicle, 2026, method="mileage",
                                               mileage_rate="0.67")
        self.assertEqual(deduction["business_miles"], "100")
        self.assertEqual(deduction["amount"], "67.00")

    def test_mileage_trip_retains_valid_odometer_readings(self):
        register = MileageRegister()
        trip = register.record_trip(
            trip_id=str(uuid4()), vehicle_id=str(uuid4()), trip_date=date(2026, 5, 1),
            purpose="business", distance="12.5", distance_unit="mile",
            business_purpose="Client visit", source_record_ids=(),
            odometer_start="1000.0", odometer_end="1012.5")
        self.assertEqual(trip.odometer_end, "1012.5")
        self.assertEqual(register.trips, (trip,))
        with self.assertRaises(ValidationError):
            register.record_trip(
                trip_id=str(uuid4()), vehicle_id=trip.vehicle_id, trip_date=date(2026, 5, 2),
                purpose="business", distance="5", distance_unit="mile",
                business_purpose="Client visit", source_record_ids=(),
                odometer_start="1020", odometer_end="1019")
        with self.assertRaises(ValidationError):
            register.record_trip(
                trip_id=str(uuid4()), vehicle_id=trip.vehicle_id, trip_date=date(2026, 5, 3),
                purpose="business", distance="5", distance_unit="mile",
                business_purpose="Client visit", source_record_ids=(),
                odometer_start="1012.5", odometer_end="1020")

    def test_actual_vehicle_expenses_are_retained_separately_from_mileage(self):
        register = MileageRegister()
        register.record_actual_expense("expense-1", date(2026, 5, 1), "75.50", "fuel")
        summary = register.actual_expense_summary(2026)
        self.assertEqual(summary["total"], "75.50")
        with self.assertRaises(ValidationError):
            register.record_actual_expense("expense-1", date(2026, 5, 2), "10.00", "fuel")

    def test_expense_sources_cannot_be_reused_as_actual_expenses(self):
        register = MileageRegister()
        register.record_expense("expense-1")
        with self.assertRaises(ValidationError):
            register.record_actual_expense("expense-1", date(2026, 5, 1), "75.50", "fuel")
        with self.assertRaises(ValidationError):
            register.record_expense("expense-1")

    def test_actual_expense_source_cannot_be_reused_for_mileage_trip(self):
        register = MileageRegister()
        register.record_actual_expense("shared-source", date(2026, 5, 1), "75.50", "fuel")
        with self.assertRaises(ValidationError):
            register.record_trip(
                trip_id=str(uuid4()), vehicle_id=str(uuid4()), trip_date=date(2026, 5, 2),
                purpose="business", distance="10", distance_unit="mile",
                business_purpose="Client visit", source_record_ids=("shared-source",))

    def test_actual_expense_amount_is_canonicalized(self):
        register = MileageRegister()
        register.record_actual_expense("fuel-source", date(2026, 5, 1), " 75.500 ", "fuel")
        self.assertEqual(register.actual_expenses[0][2], "75.500")
        self.assertEqual(register.actual_expense_summary(2026)["total"], "75.500")

    def test_deduction_summary_requires_explicit_exclusive_method(self):
        register = MileageRegister()
        vehicle = str(uuid4())
        register.record_trip(trip_id=str(uuid4()), vehicle_id=vehicle,
                             trip_date=date(2026, 5, 1), purpose="business", distance="100",
                             distance_unit="mile", business_purpose="Client visit",
                             source_record_ids=("trip-source",))
        register.record_actual_expense("fuel-source", date(2026, 5, 2), "75.50", "fuel")
        mileage = register.deduction_summary(vehicle, 2026, method="mileage", mileage_rate="0.67")
        self.assertEqual(mileage["amount"], "67.00")
        actual = register.deduction_summary(vehicle, 2026, method="actual")
        self.assertEqual(actual["amount"], "75.50")
        with self.assertRaises(ValidationError):
            register.deduction_summary(vehicle, 2026, method="mileage")
        with self.assertRaises(ValidationError):
            register.deduction_summary(vehicle, 2026, method="both")

    def test_disposal_calculates_book_gain_or_loss_without_posting(self):
        register = AssetRegister()
        asset = register.add_asset(
            asset_id=str(uuid4()), acquisition_date=date(2026, 1, 1),
            placed_in_service_date=date(2026, 1, 1), depreciable=True,
            classification_reason=None, cost="1200.00", business_use_percent="100",
            source_record_ids=(),
        )
        result = register.dispose(asset.asset_id, date(2026, 12, 31), "1300.00", "600.00",
                                  source_record_ids=("disposal-source",))
        self.assertEqual(result["gain_or_loss"], "700.00")
        self.assertEqual(result["source_record_ids"], ("disposal-source",))
        self.assertEqual(register.disposals[0]["asset_id"], asset.asset_id)
        with self.assertRaises(ValidationError):
            register.dispose(asset.asset_id, date(2026, 12, 31), "1300.00", "600.00")

    def test_asset_lifecycle_lookups_canonicalize_uuid_ids(self):
        register = AssetRegister()
        asset = register.add_asset(
            asset_id=str(uuid4()), acquisition_date=date(2026, 1, 1),
            placed_in_service_date=date(2026, 1, 1), depreciable=True,
            classification_reason=None, cost="1200.00", business_use_percent="100",
            source_record_ids=())
        compact_upper = asset.asset_id.replace("-", "").upper()
        self.assertEqual(register.book_depreciation(compact_upper, date(2026, 1, 31), 12, "0")['asset_id'],
                         asset.asset_id)
        self.assertEqual(register.dispose(compact_upper, date(2026, 12, 31), "1", "1",
                                          source_record_ids=("disposal-source",))["asset_id"],
                         asset.asset_id)
        with self.assertRaises(ValidationError):
            register.book_depreciation(asset.asset_id, date(2026, 12, 31), 12, "0")
        with self.assertRaises(ValidationError):
            register.add_improvement(asset.asset_id, improvement_id=str(uuid4()),
                                     placed_on=date(2026, 12, 31), cost="10.00",
                                     source_record_ids=("post-disposal-improvement",))

    def test_asset_retains_improvements_and_year_specific_tax_attributes(self):
        register = AssetRegister()
        asset = register.add_asset(
            asset_id=str(uuid4()), acquisition_date=date(2026, 1, 1),
            placed_in_service_date=date(2026, 1, 1), depreciable=True,
            classification_reason=None, cost="1200.00", business_use_percent="100",
            source_record_ids=())
        improvement = register.add_improvement(
            asset.asset_id, improvement_id=str(uuid4()), placed_on=date(2026, 6, 1),
            cost="300.00", source_record_ids=("invoice-improvement",))
        tax = register.add_tax_attribute(
            asset.asset_id, tax_year=2026, jurisdiction="US-Federal", method="MACRS",
            basis="300.00", source_record_ids=("tax-source-1",))
        self.assertEqual(improvement.cost, "300.00")
        self.assertEqual(tax.method, "MACRS")
        self.assertEqual(register.assets, (asset,))
        self.assertEqual(register.improvements, (improvement,))
        self.assertEqual(register.tax_attributes, (tax,))

    def test_depreciation_includes_improvements_available_by_as_of_date(self):
        register = AssetRegister()
        asset = register.add_asset(
            asset_id=str(uuid4()), acquisition_date=date(2026, 1, 1),
            placed_in_service_date=date(2026, 1, 1), depreciable=True,
            classification_reason=None, cost="1200.00", business_use_percent="100",
            source_record_ids=())
        register.add_improvement(asset.asset_id, improvement_id=str(uuid4()),
                                 placed_on=date(2026, 6, 1), cost="300.00",
                                 source_record_ids=("improvement-source",))
        before = register.book_depreciation(asset.asset_id, date(2026, 5, 31), 12, "0.00")
        after = register.book_depreciation(asset.asset_id, date(2026, 12, 31), 12, "0.00")
        self.assertEqual(before["depreciation"], "500.00")
        self.assertEqual(after["depreciation"], "1500.00")

    def test_asset_source_ids_are_validated_and_not_reused(self):
        register = AssetRegister()
        register.add_asset(
            asset_id=str(uuid4()), acquisition_date=date(2026, 1, 1),
            placed_in_service_date=date(2026, 1, 1), depreciable=True,
            classification_reason=None, cost="1200.00", business_use_percent="100",
            source_record_ids=("invoice-1",))
        with self.assertRaises(ValidationError):
            register.add_asset(
                asset_id=str(uuid4()), acquisition_date=date(2026, 1, 1),
                placed_in_service_date=date(2026, 1, 1), depreciable=True,
                classification_reason=None, cost="100.00", business_use_percent="100",
                source_record_ids=("invoice-1",))

    def test_asset_histories_are_immutable(self):
        register = AssetRegister()
        asset = register.add_asset(
            asset_id=str(uuid4()), acquisition_date=date(2026, 1, 1),
            placed_in_service_date=date(2026, 1, 1), depreciable=True,
            classification_reason=None, cost="1200.00", business_use_percent="100",
            source_record_ids=())
        register.book_depreciation(asset.asset_id, date(2026, 1, 31), 12, "0.00")
        register.dispose(asset.asset_id, date(2026, 12, 31), "1300.00", "600.00",
                         source_record_ids=("disposal-source",))
        with self.assertRaises(TypeError):
            register.depreciation_history[0]["depreciation"] = "tampered"
        with self.assertRaises(TypeError):
            register.disposals[0]["gain_or_loss"] = "tampered"
        self.assertEqual(register.depreciation_history[0]["depreciation"], "100.00")
        self.assertEqual(register.disposals[0]["gain_or_loss"], "700.00")


if __name__ == "__main__":
    unittest.main()
