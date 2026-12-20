"""Saved forecast versions: immutable versions, reason, comparison, JSON payload, runs."""
import csv
import io
import unittest
from decimal import Decimal as D

from aera.forecast_versions import (ForecastBook, ForecastVersion, ForecastVersionError, compare_forecast_versions,
                                    compare_versions, forecast_version_csv, run_forecast_version)


def book():
    return ForecastBook()


def lines(amount="100.00", party="Customer A", period="2026-01"):
    return {(party, period): D(amount)}


class ForecastVersionTests(unittest.TestCase):
    def test_save_creates_version_one_and_revision_needs_reason(self):
        b, first = book().save("plan", lines(), created_by="alice")
        self.assertEqual((first.version, first.created_by, first.method), (1, "alice", "mean"))
        with self.assertRaises(ForecastVersionError):
            b.save("plan", lines("200.00"), created_by="alice")
        b2, second = b.save("plan", lines("200.00"), created_by="bob", reason="new contract")
        self.assertEqual(second.version, 2)
        self.assertEqual(b2.latest("plan"), second)

    def test_identical_save_returns_same_version_without_new_commit(self):
        b, first = book().save("plan", lines(), created_by="alice")
        again, same = b.save("plan", lines(), created_by="alice")
        self.assertIs(again, b)
        self.assertEqual(same, first)

    def test_bad_inputs_are_refused(self):
        for bad in ({}, {("p", "2026-13"): D("1")}, {("", "2026-01"): D("1")}, {("p", "2026-01"): 1.0}):
            with self.subTest(bad=bad), self.assertRaises(ForecastVersionError):
                book().save("plan", bad, created_by="alice")
        with self.assertRaises(ForecastVersionError):
            book().save("", lines(), created_by="alice")
        with self.assertRaises(ForecastVersionError):
            book().save("plan", lines(), created_by="")
        with self.assertRaises(ForecastVersionError):
            book().latest("missing")

    def test_payload_and_json_round_trip(self):
        b, _ = book().save("plan", {("Customer A", "2026-01"): D("100.00"),
                                    ("Customer B", "2026-02"): D("250.50")}, created_by="alice")
        restored = ForecastBook.from_payload(b.to_payload())
        self.assertEqual(restored, b)
        self.assertEqual(ForecastBook.from_json(b.to_json()), b)
        with self.assertRaises(ForecastVersionError):
            ForecastBook.from_json("not json")
        with self.assertRaises(ForecastVersionError):
            ForecastBook.from_payload({"versions": [{"name": "x"}]})

    def test_compare_versions_reports_b_minus_a(self):
        b, _ = book().save("plan", {("A", "2026-01"): D("100.00")}, created_by="alice")
        b, _ = b.save("plan", {("A", "2026-01"): D("130.00"), ("B", "2026-01"): D("20.00")},
                      created_by="bob", reason="revised sales")
        result = compare_forecast_versions(b, "plan", 1, 2)
        self.assertEqual(result["total_difference"], D("50.00"))
        rows = {(r["party"], r["period"]): r for r in result["rows"]}
        self.assertEqual(rows[("A", "2026-01")]["difference"], D("30.00"))
        self.assertEqual(rows[("B", "2026-01")]["difference"], D("20.00"))
        self.assertEqual(compare_versions(b, "plan", 1, 2), result)

    def test_csv_and_run_forecast_version(self):
        b, _ = book().save("plan", {("A", "2026-01"): D("100.00"), ("A", "2026-02"): D("200.00")},
                           created_by="alice")
        csv_text = forecast_version_csv(b, "plan")
        self.assertEqual(list(csv.reader(io.StringIO(csv_text)))[0],
                         ["Forecast", "Version", "Party", "Period", "Amount"])
        self.assertIn("A,2026-01,100.00", csv_text)
        result = run_forecast_version(b, "plan", 2)
        self.assertEqual(result["parties"][0]["monthly_forecast"], D("150.00"))
        self.assertEqual(result["parties"][0]["horizon_total"], D("300.00"))
        with self.assertRaises(ForecastVersionError):
            run_forecast_version(b, "plan", 0)


if __name__ == "__main__":
    unittest.main()
