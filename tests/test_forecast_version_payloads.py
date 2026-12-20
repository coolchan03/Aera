"""Forecast version payload helpers stay pure because records_store has no forecast group."""
import unittest
from decimal import Decimal as D

from aera.forecast_versions import (ForecastBook, ForecastVersionError, export_forecast_json,
                                    forecast_version_payload, import_forecast_json,
                                    save_forecast_version_json)


class ForecastPayloadTests(unittest.TestCase):
    def setUp(self):
        self.book, self.first = ForecastBook().save(
            "Base", {("Acme", "2026-01"): D("100.00")}, "planner")

    def test_json_roundtrip_and_version_payload(self):
        text = export_forecast_json(self.book)
        restored = import_forecast_json(text)
        self.assertEqual(restored.latest("Base"), self.first)
        self.assertEqual(restored.to_json(), text)
        payload = forecast_version_payload(restored, "Base", 1)
        self.assertEqual(payload["name"], "Base")
        self.assertEqual(payload["version"], 1)
        self.assertEqual(payload["created_by"], "planner")
        self.assertEqual(payload["reason"], "")
        self.assertEqual(payload["method"], "mean")
        self.assertEqual(payload["lines"], [["Acme", "2026-01", "100.00"]])

    def test_save_new_version_from_json_requires_reason_and_keeps_old(self):
        text = export_forecast_json(self.book)
        with self.assertRaises(ForecastVersionError):
            save_forecast_version_json(text, "Base", {("Acme", "2026-01"): D("150.00")}, "planner")
        new_text, saved = save_forecast_version_json(
            text, "Base", {("Acme", "2026-01"): D("150.00")}, "planner", "Synthetic revision")
        self.assertEqual((saved.version, saved.reason), (2, "Synthetic revision"))
        restored = import_forecast_json(new_text)
        self.assertEqual(restored.get("Base", 1).lines, {("Acme", "2026-01"): D("100.00")})
        self.assertEqual(restored.get("Base", 2).lines, {("Acme", "2026-01"): D("150.00")})
        same_text, same = save_forecast_version_json(
            new_text, "Base", {("Acme", "2026-01"): D("150.00")}, "planner")
        self.assertEqual(same.version, 2)
        self.assertEqual(same_text, new_text)

    def test_damaged_json_and_bad_book_are_refused(self):
        with self.assertRaises(ForecastVersionError):
            import_forecast_json("not json")
        with self.assertRaises(ForecastVersionError):
            import_forecast_json('{"versions": "no"}')
        with self.assertRaises(ForecastVersionError):
            export_forecast_json({"not": "a book"})
        with self.assertRaises(ForecastVersionError):
            forecast_version_payload(self.book, "Missing")


if __name__ == "__main__":
    unittest.main()
