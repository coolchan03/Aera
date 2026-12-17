import csv
import io
import sys
import unittest
from decimal import Decimal
from unittest import mock

from aera.benchmarks import BenchmarkError, BenchmarkRecord, compare_to_benchmark
from aera.export import ExportDependencyError, to_csv, to_xlsx
from aera.forecasts import ForecastError, forecast_from_inputs
from aera.package import Cover, FinancialPackage, PackageError, package_provenance
from aera.reconciliation import tie_out_from_rows, tie_out
from aera.snapshots import make_snapshot


def make_pkg(rows=None):
    rows = rows or [["Line", "Amount"],
                    ['Sales, "gross"', "500.00"],
                    ["Refunds", "-20.00"]]
    return FinancialPackage(
        cover=Cover(title="Q1 package", entity="Synthetic Co", period="2026-Q1",
                    prepared_by="synthetic", source_revision=7),
        rows=rows, row_footnotes={1: ("f1",)}, footnotes={"f1": "Synthetic note"})


class PackageCsvTests(unittest.TestCase):
    def test_csv_quotes_commas_and_quotes_and_round_trips(self):
        text = to_csv(make_pkg().rows)
        parsed = list(csv.reader(io.StringIO(text)))
        self.assertEqual(parsed[1], ['Sales, "gross"', "500.00"])
        self.assertEqual(parsed[0], ["Line", "Amount"])

    def test_csv_keeps_unicode_text(self):
        pkg = make_pkg([["Ligne", "Montant"], ["Ventes €", "10.00"]])
        self.assertIn("Ventes €", to_csv(pkg.rows))


class PackageXlsxTests(unittest.TestCase):
    def test_xlsx_writes_values_readable_back(self):
        import openpyxl
        data = to_xlsx(make_pkg().rows, "Q1")
        sheet = openpyxl.load_workbook(io.BytesIO(data)).active
        self.assertEqual(sheet["A1"].value, "Line")
        self.assertEqual(sheet["B2"].value, 500)

    def test_xlsx_fails_closed_when_openpyxl_missing(self):
        with mock.patch.dict(sys.modules, {"openpyxl": None}):
            with self.assertRaises(ExportDependencyError):
                to_xlsx(make_pkg().rows, "Q1")


class PackageProvenanceTests(unittest.TestCase):
    def test_provenance_ties_package_to_snapshot(self):
        snap = make_snapshot("def-1", 2, "h" * 64, 7, (("Sales", "500.00"),))
        info = package_provenance(make_pkg(), snap)
        self.assertEqual(info["source_revision"], 7)
        self.assertEqual(info["definition_id"], "def-1")
        self.assertEqual(info["snapshot_hash"], snap.snapshot_hash)

    def test_mismatched_source_revision_is_rejected(self):
        snap = make_snapshot("def-1", 2, "h" * 64, 6, (("Sales", "500.00"),))
        with self.assertRaises(PackageError):
            package_provenance(make_pkg(), snap)


class BenchmarkTests(unittest.TestCase):
    def record(self, **over):
        base = dict(metric="gross_margin", value=Decimal("0.41"), unit="ratio",
                    source="Synthetic industry table", as_of="2025-12-31",
                    limits="Synthetic values for tests only; not comparable across regions.")
        base.update(over)
        return BenchmarkRecord(**base)

    def test_record_requires_source_date_unit_and_limits(self):
        for field in ("source", "as_of", "unit", "limits"):
            with self.subTest(field=field), self.assertRaises(BenchmarkError):
                self.record(**{field: ""})

    def test_record_rejects_float_value(self):
        with self.assertRaises(BenchmarkError):
            self.record(value=0.41)

    def test_comparison_reports_difference_and_carries_limits(self):
        result = compare_to_benchmark(self.record(), Decimal("0.45"))
        self.assertEqual(result["difference"], Decimal("0.04"))
        self.assertEqual(result["unit"], "ratio")
        self.assertIn("not comparable", result["limits"])


class ForecastTests(unittest.TestCase):
    def test_forecast_is_mean_of_supplied_months_rounded_to_cents(self):
        inputs = {"2026-01": Decimal("100.00"), "2026-02": Decimal("150.00"), "2026-03": Decimal("100.00")}
        result = forecast_from_inputs("cust-1", inputs, horizon=2)
        self.assertEqual(result["monthly_forecast"], Decimal("116.67"))
        self.assertEqual(result["horizon_total"], Decimal("233.34"))
        self.assertEqual(result["basis"], "mean of caller-supplied months")

    def test_no_inputs_is_an_error_not_a_zero_forecast(self):
        with self.assertRaises(ForecastError):
            forecast_from_inputs("cust-1", {}, horizon=2)


class ReconciliationFromRowsTests(unittest.TestCase):
    def test_tie_out_from_rows_matches_direct_tie_out(self):
        rows = [{"amount": "40.00"}, {"amount": "-0.00"}]
        direct = tie_out(Decimal("100.00"), Decimal("150.00"), Decimal("100.00"),
                         Decimal("100.00"), [Decimal("40.00"), Decimal("0")])
        via_rows = tie_out_from_rows(Decimal("100.00"), Decimal("150.00"), Decimal("100.00"),
                                     Decimal("100.00"), rows)
        self.assertEqual(via_rows.difference, direct.difference)
        self.assertEqual(via_rows.issues, direct.issues)
