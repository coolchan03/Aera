import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from uuid import uuid4

from aera.native_reports import build_native_report
from aera.permissions import Role, UserPermissions
from aera.report_dimensions import (ReportDimensionBook, SQLiteReportDimensionStore,
                                    ReportDimensionError)


class ReportDimensionTests(unittest.TestCase):
    def test_each_standard_and_custom_dimension_is_supported(self):
        company_id = str(uuid4())
        expected = {
            "customer": "customer-1", "vendor": "vendor-1", "project": "project-1",
            "location": "shop-1", "department": "sales", "class": "retail",
            "fund": "unrestricted", "custom:grant_code": "G-17",
        }
        with TemporaryDirectory() as folder:
            dimensions = ReportDimensionBook(
                company_id,
                store=SQLiteReportDimensionStore(Path(folder) / "dimensions.sqlite"), create=True)
            actor = UserPermissions("accountant", Role.ACCOUNTANT, (company_id,))
            dimensions.assign_split("split-1", expected, date(2026, 1, 1),
                                    source_id="all-dimensions", actor=actor)
            self.assertEqual(dimensions.dimensions_for_split("split-1", date(2026, 1, 1)), expected)

    def test_native_report_filters_and_groups_by_durable_split_dimensions(self):
        company_id = str(uuid4())
        sales, cash = "a" * 32, "b" * 32
        snapshot = SimpleNamespace(generation=1, payload_hash="c" * 64,
                                   metadata={"company_id": company_id, "currency": "USD"})
        native = SimpleNamespace(book=SimpleNamespace(fraction=100), details={
            "accounts": [{"id": sales, "type": "INCOME"}, {"id": cash, "type": "BANK"}],
            "transactions": [{"id": "txn", "posted_on": "2026-04-01", "currency": "USD",
                              "splits": [
                                  {"id": "sale-a", "account_id": sales,
                                   "value": {"num": -6000, "denom": 100}},
                                  {"id": "cash-a", "account_id": cash,
                                   "value": {"num": 6000, "denom": 100}},
                                  {"id": "sale-b", "account_id": sales,
                                   "value": {"num": -4000, "denom": 100}},
                                  {"id": "cash-b", "account_id": cash,
                                   "value": {"num": 4000, "denom": 100}},
                              ]}],
        })
        with TemporaryDirectory() as folder:
            dimensions = ReportDimensionBook(
                company_id,
                store=SQLiteReportDimensionStore(Path(folder) / "dimensions.sqlite"), create=True)
            actor = UserPermissions("accountant", Role.ACCOUNTANT, (company_id,))
            dimensions.assign_split("sale-a", {"customer": "customer-a", "custom:project": "job-1"},
                                    date(2026, 1, 1), source_id="map-a", actor=actor)
            dimensions.assign_split("cash-a", {"customer": "customer-a", "location": "north"},
                                    date(2026, 1, 1), source_id="map-b", actor=actor)
            dimensions.assign_split("sale-b", {"customer": "customer-b", "custom:project": "job-2"},
                                    date(2026, 1, 1), source_id="map-c", actor=actor)
            dimensions.assign_split("cash-b", {"customer": "customer-b", "location": "south"},
                                    date(2026, 1, 1), source_id="map-d", actor=actor)
            reopened = ReportDimensionBook(company_id,
                                           store=dimensions.store)
            report = build_native_report(
                snapshot, native, "income_summary", date(2026, 1, 1), date(2026, 12, 31),
                "accrual", dimension_book=reopened, filters={"customer": "customer-a"},
                group_by=("customer", "custom:project"))
            self.assertEqual(report.income_summary, {sales: "-60.00"})
            self.assertEqual(report.grouped_columns, {
                ("customer-a", ""): {cash: "60.00"},
                ("customer-a", "job-1"): {sales: "-60.00"}})
            self.assertEqual(len(reopened.assignments), 4)

    def test_dimension_changes_are_effective_dated_and_company_scoped(self):
        company_id = str(uuid4())
        with TemporaryDirectory() as folder:
            store = SQLiteReportDimensionStore(Path(folder) / "dimensions.sqlite")
            dimensions = ReportDimensionBook(company_id, store=store, create=True)
            actor = UserPermissions("accountant", Role.ACCOUNTANT, (company_id,))
            dimensions.assign_split("split-1", {"location": "north"}, date(2026, 1, 1),
                                    source_id="first", actor=actor)
            dimensions.assign_split("split-1", {"location": "south"}, date(2026, 7, 1),
                                    source_id="second", actor=actor)
            reopened = ReportDimensionBook(company_id, store=store)
            self.assertEqual(reopened.dimensions_for_split("split-1", date(2026, 6, 30)),
                             {"location": "north"})
            self.assertEqual(reopened.dimensions_for_split("split-1", date(2026, 7, 1)),
                             {"location": "south"})
            with self.assertRaises(ReportDimensionError):
                ReportDimensionBook(str(uuid4()), store=store)

    def test_dimension_assignment_requires_scoped_accounting_permission(self):
        company_id = str(uuid4())
        with TemporaryDirectory() as folder:
            dimensions = ReportDimensionBook(
                company_id, store=SQLiteReportDimensionStore(Path(folder) / "dimensions.sqlite"),
                create=True)
            viewer = UserPermissions("viewer", Role.VIEWER, (company_id,))
            with self.assertRaises(PermissionError):
                dimensions.assign_split("split-1", {"fund": "restricted"}, date(2026, 1, 1),
                                        source_id="map-1", actor=viewer)


if __name__ == "__main__":
    unittest.main()
