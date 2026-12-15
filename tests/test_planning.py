import unittest
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from types import MappingProxyType

from aera.planning import AccountBalanceObservation, OverheadAllocationBook, PlanningBook, PlanningError
from aera.models import AccountView, BookView
from aera.reports import ReportEngine, SourcePosting
from aera.validation import validate_posting
from aera.time_tracking import TimeEntryBook


class PlanningTests(unittest.TestCase):
    def test_overhead_native_posting_receipt_reopens_and_reconciles_exact_splits(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from aera.models import PostingCommand, SplitInput
        from aera.planning import OverheadAllocationBook, SQLiteOverheadAllocationStore

        with TemporaryDirectory() as folder:
            store = SQLiteOverheadAllocationStore(Path(folder) / "overhead.sqlite")
            company_id = "12345678-1234-4234-8234-123456789abc"
            book = OverheadAllocationBook(store=store, book_id=company_id, create=True)
            book.define_pool("rent", "Rent", "100.00", "rent-source")
            book.define_driver("rent", "labor_hours", {"job-a": "3", "job-b": "1"}, "hours-review")
            book.allocate("rent", period_start=date(2026, 1, 1), period_end=date(2026, 1, 31),
                          run_id="run-1", targets={"job-a": "hour", "job-b": "hour"})
            command = book.posting_command(
                "run-1", company_id=company_id, currency="USD", pool_account_id="c" * 32,
                target_account_ids={"job-a": "a" * 32, "job-b": "b" * 32})
            splits = tuple({"account_id": split.account_id, "value": split.value,
                            "memo": split.memo} for split in command.splits)
            receipt = {"command_id": command.command_id, "generation": 1,
                       "payload_hash": "d" * 64, "native_transaction_id": "native-run"}
            book.record_posting_receipt("run-1", receipt, splits)
            reopened = OverheadAllocationBook(store=store, book_id=company_id)
            transaction = {"id": "native-run", "posted_on": "2026-01-31", "splits": [
                {"account_id": split["account_id"], "memo": split["memo"],
                 "value": {"num": int(float(split["value"]) * 100), "denom": 100}}
                for split in splits]}
            result = reopened.reconcile_posting("run-1", transaction)
            self.assertEqual(result["allocated_total"], "100.00")
            self.assertEqual(result["native_transaction_id"], "native-run")
            transaction["splits"][0]["value"]["num"] += 1
            with self.assertRaisesRegex(PlanningError, "differ"):
                reopened.reconcile_posting("run-1", transaction)

    def test_profitability_rollup_subtracts_direct_and_allocated_overhead_costs(self):
        overhead = OverheadAllocationBook(book_id="company-1")
        overhead.define_pool("rent", "Rent", "100.00", "rent-source")
        overhead.define_driver("rent", "labor_hours", {"job-a": "3", "job-b": "1"},
                               "reviewed-hours")
        overhead.allocate("rent", period_start=date(2026, 1, 1), period_end=date(2026, 1, 31),
                          run_id="run-1", targets={"job-a": "hour", "job-b": "hour"})
        planning = PlanningBook(book_id="company-1")
        planning.add("revenue-a", "job-a", "customer_revenue", "300.00", date(2026, 1, 8), "sale-a")
        planning.add("cost-a", "job-a", "customer_cost", "100.00", date(2026, 1, 9), "cost-a")
        planning.add("revenue-b", "job-b", "customer_revenue", "150.00", date(2026, 1, 10), "sale-b")
        planning.add("cost-b", "job-b", "customer_cost", "50.00", date(2026, 1, 11), "cost-b")
        report = planning.customer_profitability_with_overhead(
            date(2026, 1, 1), date(2026, 1, 31), overhead, ("run-1",))
        self.assertEqual(dict(report["job-a"]), {
            "revenue": "300.00", "direct_cost": "100.00", "allocated_overhead": "75.00",
            "profit": "125.00", "overhead_cost_per_unit": "25.0000", "unit": "hour",
            "source_ids": ("cost-a", "overhead-run:run-1", "rent-source", "reviewed-hours", "sale-a")})
        self.assertEqual(report["job-b"]["profit"], "75.00")

    def test_profitability_rollup_supports_hour_item_job_and_customer_targets(self):
        overhead = OverheadAllocationBook(book_id="company-1")
        targets = {
            "labor_hours": ("worker-a", "hour"), "units": ("item-a", "item"),
            "project_usage": ("job-a", "project"), "revenue": ("customer-a", "dollar"),
        }
        run_ids = []
        for index, (driver, (target, unit)) in enumerate(targets.items(), start=1):
            pool_id = f"pool-{index}"
            run_id = f"run-{index}"
            overhead.define_pool(pool_id, pool_id, "40.00", f"pool-source-{index}")
            overhead.define_driver(pool_id, driver, {target: "2"}, f"driver-source-{index}")
            overhead.allocate(pool_id, period_start=date(2026, 1, 1),
                              period_end=date(2026, 1, 31), run_id=run_id,
                              targets={target: unit})
            run_ids.append(run_id)
        planning = PlanningBook(book_id="company-1")
        for index, target in enumerate((item[0] for item in targets.values()), start=1):
            planning.add(f"revenue-{index}", target, "target_revenue", "300.00",
                         date(2026, 1, 10), f"sale-{index}")
            planning.add(f"cost-{index}", target, "target_cost", "100.00",
                         date(2026, 1, 11), f"cost-source-{index}")
        result = planning.target_profitability_with_overhead(
            date(2026, 1, 1), date(2026, 1, 31), overhead, run_ids)
        for target, unit in targets.values():
            self.assertEqual(result[target]["profit"], "160.00")
            self.assertEqual(result[target]["overhead_cost_per_unit"], "20.0000")
            self.assertEqual(result[target]["unit"], unit)

    def test_durable_overhead_book_reopens_evidence_drivers_allocation_and_reversal(self):
        from aera.planning import SQLiteOverheadAllocationStore

        with TemporaryDirectory() as directory:
            path = Path(directory) / "overhead.sqlite"
            store = SQLiteOverheadAllocationStore(path)
            book = OverheadAllocationBook(store=store, book_id="company-1", create=True)
            book.define_pool("rent", "Shop rent", "100.00", "rent-invoice")
            book.record_driver_observation(
                observation_id="hours-a", pool_id="rent", driver="labor_hours",
                target_id="job-a", quantity="3", occurred_on=date(2026, 1, 10),
                source_id="time-a", reviewed_by="manager")
            book.record_driver_observation(
                observation_id="hours-b", pool_id="rent", driver="labor_hours",
                target_id="job-b", quantity="1", occurred_on=date(2026, 1, 11),
                source_id="time-b", reviewed_by="manager")
            book.define_driver_from_observations(
                "rent", "labor_hours", period_start=date(2026, 1, 1),
                period_end=date(2026, 1, 31), source_id="reviewed-hours")
            book.allocate("rent", period_start=date(2026, 1, 1),
                          period_end=date(2026, 1, 31), run_id="allocation-1",
                          targets={"job-a": "hours", "job-b": "hours"})
            book.reverse("allocation-1", "reversal-1", "reversal-review")

            reopened = OverheadAllocationBook(
                store=SQLiteOverheadAllocationStore(path), book_id="company-1")
            self.assertEqual(len(reopened.allocations), 2)
            self.assertEqual(reopened.allocations[0].allocations,
                             {"job-a": "75.00", "job-b": "25.00"})
            self.assertEqual(reopened.allocations[1].reverses_run_id, "allocation-1")
            self.assertTrue(reopened.posting_command(
                "allocation-1", company_id="company-1", currency="USD",
                pool_account_id="overhead", target_account_ids={
                    "job-a": "job-expense-a", "job-b": "job-expense-b"}).splits[0].memo.startswith(
                        "Overhead pool rent; allocation run allocation-1"))
            self.assertEqual(reopened.allocation_rates("allocation-1"), {
                "job-a": {"driver_quantity": "3", "driver_unit": "hours",
                          "allocated_overhead": "75.00", "cost_per_driver_unit": "25.0000"},
                "job-b": {"driver_quantity": "1", "driver_unit": "hours",
                          "allocated_overhead": "25.00", "cost_per_driver_unit": "25.0000"},
            })

    def test_durable_overhead_book_rejects_stale_writer_and_keeps_memory_consistent(self):
        from aera.planning import SQLiteOverheadAllocationStore

        with TemporaryDirectory() as directory:
            path = Path(directory) / "overhead.sqlite"
            first = OverheadAllocationBook(
                store=SQLiteOverheadAllocationStore(path), book_id="company-1", create=True)
            stale = OverheadAllocationBook(
                store=SQLiteOverheadAllocationStore(path), book_id="company-1")
            first.define_pool("rent", "Rent", "100.00", "rent-source")
            with self.assertRaises(PlanningError):
                stale.define_pool("utilities", "Utilities", "25.00", "utility-source")
            self.assertEqual(stale._pools, {})
            reopened = OverheadAllocationBook(
                store=SQLiteOverheadAllocationStore(path), book_id="company-1")
            self.assertEqual(tuple(reopened._pools), ("rent",))

    def test_durable_planning_book_reopens_entries_benchmarks_and_goal_revisions(self):
        from aera.planning import SQLitePlanningStore

        with TemporaryDirectory() as directory:
            path = Path(directory) / "planning.sqlite"
            store = SQLitePlanningStore(path)
            book = PlanningBook(store=store, book_id="company-1", create=True)
            book.add("sale-1", "customer-1", "customer_revenue", "125.00",
                     date(2026, 1, 10), "invoice-1")
            book.add_benchmark("benchmark-1", "gross-margin", "42.5", "industry-report",
                               date(2026, 1, 1), "%", "manufacturing only")
            book.define_goal("profit-1", "Profit", "net_profit", "100.00",
                             date(2026, 1, 1), date(2026, 1, 31))
            book.revise_goal("profit-1", target="150.00", name="Revised profit")

            reopened = PlanningBook(store=SQLitePlanningStore(path), book_id="company-1")
            self.assertEqual(reopened.entries[0].source_id, "invoice-1")
            self.assertEqual(reopened.benchmarks(metric="gross-margin")[0].comparability_limits,
                             "manufacturing only")
            self.assertEqual(reopened.goals[0].target, "150.00")
            self.assertEqual(tuple(goal.target for goal in reopened.goal_history),
                             ("100.00", "150.00"))

    def test_durable_planning_book_rejects_stale_writers_without_losing_snapshot(self):
        from aera.planning import SQLitePlanningStore

        with TemporaryDirectory() as directory:
            path = Path(directory) / "planning.sqlite"
            store = SQLitePlanningStore(path)
            first = PlanningBook(store=store, book_id="company-1", create=True)
            stale = PlanningBook(store=SQLitePlanningStore(path), book_id="company-1")
            first.add("entry-1", "customer-1", "customer_revenue", "10.00",
                      date(2026, 1, 1), "source-1")
            with self.assertRaises(PlanningError):
                stale.add("entry-stale", "customer-1", "customer_revenue", "20.00",
                          date(2026, 1, 2), "source-stale")
            self.assertEqual(stale.entries, ())
            reopened = PlanningBook(store=SQLitePlanningStore(path), book_id="company-1")
            self.assertEqual(tuple(entry.source_id for entry in reopened.entries), ("source-1",))

    def test_durable_planning_book_rejects_tampered_snapshot(self):
        from aera.planning import SQLitePlanningStore

        with TemporaryDirectory() as directory:
            path = Path(directory) / "planning.sqlite"
            book = PlanningBook(store=SQLitePlanningStore(path), book_id="company-1", create=True)
            book.add("entry-1", "customer-1", "customer_revenue", "10.00",
                     date(2026, 1, 1), "source-1")
            with closing(sqlite3.connect(path)) as connection:
                with connection:
                    connection.execute("UPDATE planning_state SET payload=? WHERE book_id=?",
                                       ('{"entries":[],"benchmarks":[],"goals":[]}', "company-1"))
            with self.assertRaises(PlanningError):
                PlanningBook(store=SQLitePlanningStore(path), book_id="company-1")

    def test_durable_planning_book_rejects_goal_history_without_initial_revision(self):
        from aera.planning import SQLitePlanningStore

        with TemporaryDirectory() as directory:
            store = SQLitePlanningStore(Path(directory) / "planning.sqlite")
            store.save("company-1", 0, {
                "entries": [], "benchmarks": [], "goals": [{
                    "goal_id": "profit-1", "name": "Profit", "metric": "net_profit",
                    "target": "100.00", "unit": "currency", "period_start": "2026-01-01",
                    "period_end": "2026-01-31", "account_ids": [], "revision": 3,
                }],
            })
            with self.assertRaises(PlanningError):
                PlanningBook(store=store, book_id="company-1")

    def test_overhead_labor_driver_captures_approved_time_entries(self):
        time = TimeEntryBook()
        time.record_entry("time-1", "worker-1", "job-a", "labor", "10", "25",
                          date(2026, 12, 2), "timesheet-a")
        time.approve("time-1", "manager", date(2026, 12, 3))
        time.record_entry("time-2", "worker-2", "job-b", "labor", "30", "30",
                          date(2026, 12, 3), "timesheet-b")
        time.approve("time-2", "manager", date(2026, 12, 4))
        book = OverheadAllocationBook()
        book.define_pool("rent", "Shop rent", "1200.00", "rent-invoice")

        first = book.capture_time_entries(
            "rent", time, period_start=date(2026, 12, 1), period_end=date(2026, 12, 31))
        second = book.capture_time_entries(
            "rent", time, period_start=date(2026, 12, 1), period_end=date(2026, 12, 31))
        driver = book.define_driver_from_observations(
            "rent", "labor_hours", period_start=date(2026, 12, 1),
            period_end=date(2026, 12, 31), source_id="reviewed-time-batch")

        self.assertEqual(len(first), 2)
        self.assertEqual(second, first)
        self.assertEqual(driver.weights, {"job-a": "10", "job-b": "30"})
        self.assertEqual(set(driver.evidence_source_ids), {item.source_id for item in first})

    def test_overhead_time_capture_rejects_pending_entries_in_period(self):
        time = TimeEntryBook()
        time.record_entry("time-1", "worker-1", "job-a", "labor", "10", "25",
                          date(2026, 12, 2), "timesheet-a")
        book = OverheadAllocationBook()
        book.define_pool("rent", "Shop rent", "1200.00", "rent-invoice")

        with self.assertRaises(PlanningError):
            book.capture_time_entries(
                "rent", time, period_start=date(2026, 12, 1), period_end=date(2026, 12, 31))

    def test_overhead_driver_can_be_built_from_reviewed_period_work_records(self):
        book = OverheadAllocationBook()
        book.define_pool("rent", "Shop rent", "1200.00", "rent-invoice")
        book.record_driver_observation(
            observation_id="time-1", pool_id="rent", driver="labor_hours",
            target_id="job-a", quantity="10.00", occurred_on=date(2026, 12, 2),
            source_id="timesheet-a", reviewed_by="manager")
        book.record_driver_observation(
            observation_id="time-2", pool_id="rent", driver="labor_hours",
            target_id="job-b", quantity="30.00", occurred_on=date(2026, 12, 3),
            source_id="timesheet-b", reviewed_by="manager")
        book.record_driver_observation(
            observation_id="time-old", pool_id="rent", driver="labor_hours",
            target_id="job-b", quantity="100.00", occurred_on=date(2026, 11, 30),
            source_id="timesheet-old", reviewed_by="manager")
        driver = book.define_driver_from_observations(
            "rent", "labor_hours", period_start=date(2026, 12, 1),
            period_end=date(2026, 12, 31), source_id="reviewed-timesheet-batch")
        self.assertEqual(driver.weights, {"job-a": "10.00", "job-b": "30.00"})
        run = book.allocate("rent", period_start=date(2026, 12, 1),
                            period_end=date(2026, 12, 31), run_id="allocation-1",
                            targets={"job-a": "hour", "job-b": "hour"})
        self.assertEqual(run["allocations"], {"job-a": "300.00", "job-b": "900.00"})
        self.assertIn("timesheet-a", run["source_ids"])
        self.assertIn("timesheet-b", run["source_ids"])
        self.assertNotIn("timesheet-old", run["source_ids"])

    def test_overhead_observations_require_review_and_driver_period_match(self):
        book = OverheadAllocationBook()
        book.define_pool("rent", "Shop rent", "100.00", "rent-invoice")
        with self.assertRaises(PlanningError):
            book.record_driver_observation(
                observation_id="time-1", pool_id="rent", driver="labor_hours",
                target_id="job-a", quantity="1", occurred_on=date(2026, 12, 2),
                source_id="timesheet-a", reviewed_by=" ")
        book.record_driver_observation(
            observation_id="time-1", pool_id="rent", driver="labor_hours",
            target_id="job-a", quantity="1", occurred_on=date(2026, 12, 2),
            source_id="timesheet-a", reviewed_by="manager")
        book.define_driver_from_observations("rent", "labor_hours",
                                             period_start=date(2026, 12, 1),
                                             period_end=date(2026, 12, 31),
                                             source_id="timesheet-batch")
        with self.assertRaises(PlanningError):
            book.allocate("rent", period_start=date(2026, 11, 1),
                          period_end=date(2026, 11, 30), run_id="allocation-1",
                          targets={"job-a": "hour"})

    def test_overhead_allocation_uses_versioned_drivers_and_reconciles_exactly(self):
        from aera.planning import OverheadAllocationBook
        book = OverheadAllocationBook()
        book.define_pool("rent", "Facility rent", "100.00", "rent-bill")
        plan = book.define_driver("rent", "labor_hours", {"job-a": "1", "job-b": "2"},
                                  "hours-review-1")
        result = book.allocate("rent", period_start=date(2026, 1, 1), period_end=date(2026, 1, 31),
                               run_id="run-1", targets={"job-a": "hour", "job-b": "hour"})
        self.assertEqual(plan.version, 1)
        self.assertEqual(result["allocations"]["job-a"], "33.33")
        self.assertEqual(result["allocations"]["job-b"], "66.67")
        self.assertEqual(result["allocated_total"], result["pool_amount"])
        self.assertEqual(result["source_ids"], ("hours-review-1", "rent-bill"))
        self.assertEqual(result["target_units"]["job-a"], "hour")
        account_map = {"job-a": "11111111-1111-4111-8111-111111111111",
                       "job-b": "22222222-2222-4222-8222-222222222222"}
        command = book.posting_command(
            "run-1", company_id="12345678-1234-4234-8234-123456789abc", currency="USD",
            pool_account_id="33333333-3333-4333-8333-333333333333", target_account_ids=account_map)
        checked = validate_posting(command, BookView(
            "12345678-1234-4234-8234-123456789abc", "USD", 100, tuple(
                AccountView(account_id, "12345678-1234-4234-8234-123456789abc", "USD", 100, "EXPENSE")
                for account_id in (*account_map.values(), "33333333-3333-4333-8333-333333333333"))))
        self.assertEqual(sum(split.value_minor for split in checked.splits), 0)
        self.assertEqual(tuple((split.account_id, split.value) for split in command.splits),
                         (("11111111-1111-4111-8111-111111111111", "33.33"),
                          ("22222222-2222-4222-8222-222222222222", "66.67"),
                          ("33333333-3333-4333-8333-333333333333", "-100.00")))
        revised = book.define_driver("rent", "labor_hours", {"job-a": "3", "job-b": "1"},
                                     "hours-review-2")
        self.assertEqual(revised.version, 2)
        second = book.allocate("rent", period_start=date(2026, 1, 1),
                                period_end=date(2026, 1, 31), run_id="run-2",
                                targets={"job-a": "hour", "job-b": "hour"})
        self.assertEqual(second["allocations"], {"job-a": "75.00", "job-b": "25.00"})
        with self.assertRaises(PlanningError):
            book.reverse("run-1", "reverse-1", "hours-review-1")
        reversal = book.reverse("run-1", "reverse-1", "reversal-review-1")
        self.assertEqual(reversal["reverses_run_id"], "run-1")
        self.assertEqual(reversal["allocated_total"], "-100.00")
        reverse_command = book.posting_command(
            "reverse-1", company_id="12345678-1234-4234-8234-123456789abc", currency="USD",
            pool_account_id="33333333-3333-4333-8333-333333333333", target_account_ids=account_map)
        self.assertEqual(tuple(split.value for split in reverse_command.splits),
                         ("-33.33", "-66.67", "100.00"))
        with self.assertRaises(PlanningError):
            book.reverse("run-1", "reverse-again", "reversal-review-2")

    def test_overhead_allocation_rejects_incomplete_and_invalid_inputs(self):
        from aera.planning import OverheadAllocationBook
        book = OverheadAllocationBook()
        book.define_pool("utilities", "Utilities", "10.00", "utility-bill")
        book.define_driver("utilities", "units", {"product-a": "1"}, "units-review")
        with self.assertRaises(PlanningError):
            book.allocate("utilities", period_start=date(2026, 2, 1), period_end=date(2026, 1, 1),
                          run_id="invalid", targets={"product-a": "item"})
        with self.assertRaises(PlanningError):
            book.define_driver("utilities", "items", {"product-a": "1"}, "another-review")
        with self.assertRaises(PlanningError):
            book.allocate("utilities", period_start=date(2026, 1, 1), period_end=date(2026, 1, 31),
                          run_id="missing-target", targets={"product-b": "item"})

    def test_financial_goals_measure_profit_cash_and_roi_from_report_sources(self):
        report = ReportEngine().build((
            SourcePosting("cash", "ASSET", "200.00", date(2026, 1, 1), "opening-cash", "accrual"),
            SourcePosting("capital", "EQUITY", "-200.00", date(2026, 1, 1), "opening-capital", "accrual"),
            SourcePosting("sales", "INCOME", "-100.00", date(2026, 1, 2), "sale-1", "accrual"),
            SourcePosting("supplies", "EXPENSE", "40.00", date(2026, 1, 3), "bill-1", "accrual"),
        ), basis="accrual", generation=3, book_hash="a" * 64,
            period_start=date(2026, 1, 1), period_end=date(2026, 1, 31))
        book = PlanningBook()
        book.define_goal("profit-q1", "Profit target", "net_profit", "50.00",
                         date(2026, 1, 1), date(2026, 1, 31))
        book.define_goal("cash-floor", "Cash floor", "cash_balance", "180.00",
                         date(2026, 1, 1), date(2026, 1, 31), account_ids=("cash",))
        book.define_goal("roi-target", "ROI target", "roi", "25.00",
                         date(2026, 1, 1), date(2026, 1, 31), account_ids=("capital",))

        profit = book.evaluate_goal("profit-q1", report)
        cash = book.evaluate_goal("cash-floor", report, account_balances=(
            AccountBalanceObservation("cash", "205.00", date(2026, 1, 31), "statement-1"),))
        roi = book.evaluate_goal("roi-target", report, account_balances=(
            AccountBalanceObservation("capital", "-200.00", date(2026, 1, 31), "capital-statement"),))

        self.assertEqual(profit["actual"], "60.00")
        self.assertEqual(profit["progress_percent"], "120.00")
        self.assertTrue(profit["target_met"])
        self.assertEqual(cash["actual"], "205.00")
        self.assertEqual(cash["source_ids"], ("statement-1",))
        self.assertEqual(roi["actual"], "30.00")
        self.assertEqual(roi["unit"], "percent")
        self.assertEqual(roi["source_ids"], ("bill-1", "capital-statement", "sale-1"))
        self.assertIsInstance(roi, MappingProxyType)
        self.assertIs(book.evaluate_goal("roi-target", report, account_balances=(
            AccountBalanceObservation("capital", "-200.00", date(2026, 1, 31), "capital-statement"),)), roi)

    def test_cash_goal_requires_one_period_end_observation_per_account(self):
        report = ReportEngine().build((
            SourcePosting("sales", "INCOME", "-10", date(2026, 1, 2), "sale", "accrual"),
        ), basis="accrual", generation=1, book_hash="b" * 64,
            period_start=date(2026, 1, 1), period_end=date(2026, 1, 31))
        book = PlanningBook()
        book.define_goal("cash", "Cash", "cash_balance", "100", date(2026, 1, 1),
                         date(2026, 1, 31), account_ids=("checking", "savings"))
        checking = AccountBalanceObservation("checking", "75", date(2026, 1, 31), "stmt-checking")
        with self.assertRaises(PlanningError):
            book.evaluate_goal("cash", report)
        with self.assertRaises(PlanningError):
            book.evaluate_goal("cash", report, account_balances=(checking,))
        wrong_date = AccountBalanceObservation("savings", "50", date(2026, 1, 30), "stmt-savings")
        with self.assertRaises(PlanningError):
            book.evaluate_goal("cash", report, account_balances=(checking, wrong_date))
        savings = AccountBalanceObservation("savings", "50", date(2026, 1, 31), "stmt-savings")
        result = book.evaluate_goal("cash", report, account_balances=(checking, savings))
        self.assertEqual(result["actual"], "125")
        self.assertEqual(result["source_ids"], ("stmt-checking", "stmt-savings"))
        self.assertTrue(result["target_met"])
        changed = AccountBalanceObservation("savings", "20", date(2026, 1, 31), "stmt-savings-new")
        self.assertIsNot(book.evaluate_goal("cash", report, account_balances=(checking, changed)), result)

    def test_goal_revisions_are_versioned_and_zero_investment_roi_fails(self):
        report = ReportEngine().build((
            SourcePosting("sales", "INCOME", "-10", date(2026, 1, 2), "sale", "accrual"),
            SourcePosting("capital", "EQUITY", "0", date(2026, 1, 2), "investment", "accrual"),
        ), basis="accrual", generation=1, book_hash="c" * 64,
            period_start=date(2026, 1, 1), period_end=date(2026, 1, 31))
        book = PlanningBook()
        book.define_goal("roi", "ROI", "roi", "20", date(2026, 1, 1), date(2026, 1, 31),
                         account_ids=("capital",))
        with self.assertRaises(PlanningError):
            book.evaluate_goal("roi", report, account_balances=(
                AccountBalanceObservation("capital", "0", date(2026, 1, 31), "capital-zero"),))
        revised = book.revise_goal("roi", target="30", name="Revised ROI")
        self.assertEqual(revised.revision, 2)
        self.assertEqual(len(book.goal_history), 2)
        self.assertEqual(book.goals[0], revised)

    def test_goal_forecast_is_source_linked_and_compares_period_to_date_actual(self):
        from aera.planning import SQLitePlanningStore

        with TemporaryDirectory() as directory:
            path = Path(directory) / "planning.sqlite"
            book = PlanningBook(store=SQLitePlanningStore(path), book_id="company-1", create=True)
            book.define_goal("profit", "Quarter profit", "net_profit", "100",
                             date(2026, 1, 1), date(2026, 3, 31))
            report = ReportEngine().build((
                SourcePosting("sales", "INCOME", "-60", date(2026, 1, 10), "sales-source", "accrual"),
                SourcePosting("cost", "EXPENSE", "20", date(2026, 1, 12), "cost-source", "accrual"),
            ), basis="accrual", generation=4, book_hash="d" * 64,
                period_start=date(2026, 1, 1), period_end=date(2026, 1, 31))
            book.record_goal_forecast("forecast-1", "profit", report, as_of=date(2026, 1, 31),
                                      projected_amount="120", source_ids=("approved-plan-v3",))
            reopened = PlanningBook(store=SQLitePlanningStore(path), book_id="company-1")
            result = reopened.evaluate_goal("profit", report, forecast_id="forecast-1")
            self.assertEqual(result["actual"], "40")
            self.assertEqual(result["source_ids"], ("cost-source", "sales-source"))
            self.assertEqual(result["projected"], "120")
            self.assertEqual(result["projected_progress_percent"], "120.00")
            self.assertTrue(result["projected_target_met"])
            self.assertEqual(result["forecast_source_ids"], ("approved-plan-v3",))
            with self.assertRaises(PlanningError):
                reopened.evaluate_goal("profit", report, forecast_id="missing")
            with self.assertRaises(PlanningError):
                reopened.record_goal_forecast(
                    "forecast-2", "profit", report, as_of=date(2026, 1, 31),
                    projected_amount="130", source_ids=("sales-source",))

    def test_goal_forecast_rejects_revision_or_snapshot_mismatch(self):
        book = PlanningBook()
        book.define_goal("profit", "Profit", "net_profit", "100",
                         date(2026, 1, 1), date(2026, 1, 31))
        report = ReportEngine().build((
            SourcePosting("sales", "INCOME", "-60", date(2026, 1, 10), "sales-source", "accrual"),
        ), basis="accrual", generation=4, book_hash="e" * 64,
            period_start=date(2026, 1, 1), period_end=date(2026, 1, 15))
        book.record_goal_forecast("forecast-1", "profit", report, as_of=date(2026, 1, 15),
                                  projected_amount="120", source_ids=("plan-source",))
        book.revise_goal("profit", target="125")
        with self.assertRaises(PlanningError):
            book.evaluate_goal("profit", report, forecast_id="forecast-1")

    def test_goal_portfolio_report_combines_actual_and_forecast_progress(self):
        book = PlanningBook(book_id="company-1")
        book.define_goal("profit", "Profit", "net_profit", "50",
                         date(2026, 1, 1), date(2026, 1, 31))
        book.define_goal("cash", "Cash floor", "cash_balance", "100",
                         date(2026, 1, 1), date(2026, 1, 31), account_ids=("checking",))
        report = ReportEngine().build((
            SourcePosting("sale", "INCOME", "-40", date(2026, 1, 10), "sale-source", "accrual"),
        ), basis="accrual", generation=2, book_hash="f" * 64,
            period_start=date(2026, 1, 1), period_end=date(2026, 1, 31))
        book.record_goal_forecast("profit-forecast", "profit", report, as_of=date(2026, 1, 31),
                                  projected_amount="60", source_ids=("approved-profit-plan",))
        book.record_goal_forecast("cash-forecast", "cash", report, as_of=date(2026, 1, 31),
                                  projected_amount="120", source_ids=("approved-cash-plan",),
                                  account_balances=(AccountBalanceObservation(
                                      "checking", "90", date(2026, 1, 31), "bank-statement"),))
        portfolio = book.goal_portfolio_report({
            "profit": {"report": report, "forecast_id": "profit-forecast"},
            "cash": {"report": report, "forecast_id": "cash-forecast",
                     "account_balances": (AccountBalanceObservation(
                         "checking", "90", date(2026, 1, 31), "bank-statement"),)},
        })
        self.assertEqual(portfolio["goal_count"], 2)
        self.assertEqual(portfolio["goals"]["profit"]["actual"], "40")
        self.assertEqual(portfolio["goals"]["profit"]["projected"], "60")
        self.assertEqual(portfolio["goals"]["cash"]["actual"], "90")
        self.assertFalse(portfolio["goals"]["cash"]["target_met"])
        self.assertTrue(portfolio["goals"]["cash"]["projected_target_met"])
        self.assertEqual(portfolio["source_ids"], (
            "approved-cash-plan", "approved-profit-plan", "bank-statement", "sale-source"))
        with self.assertRaises(PlanningError):
            book.goal_portfolio_report({"profit": {"report": report}})

    def test_roi_goal_forecast_reports_exact_return_against_invested_capital(self):
        book = PlanningBook(book_id="company-1")
        book.define_goal("roi", "Return on invested capital", "roi", "25.00",
                         date(2026, 1, 1), date(2026, 1, 31), account_ids=("owner-capital",))
        report = ReportEngine().build((
            SourcePosting("sales", "INCOME", "-100.00", date(2026, 1, 10), "sales-source", "accrual"),
            SourcePosting("supplies", "EXPENSE", "40.00", date(2026, 1, 12), "expense-source", "accrual"),
        ), basis="accrual", generation=5, book_hash="2" * 64,
            period_start=date(2026, 1, 1), period_end=date(2026, 1, 31))
        balance = AccountBalanceObservation(
            "owner-capital", "-200.00", date(2026, 1, 31), "capital-statement-source")
        book.record_goal_forecast("roi-forecast", "roi", report, as_of=date(2026, 1, 31),
                                  projected_amount="35.00", source_ids=("approved-roi-plan",),
                                  account_balances=(balance,))
        result = book.goal_portfolio_report({
            "roi": {"report": report, "forecast_id": "roi-forecast",
                    "account_balances": (balance,)},
        })["goals"]["roi"]
        self.assertEqual(result["actual"], "30.00")
        self.assertEqual(result["unit"], "percent")
        self.assertEqual(result["progress_percent"], "120.00")
        self.assertEqual(result["projected"], "35.00")
        self.assertEqual(result["projected_progress_percent"], "140.00")
        self.assertTrue(result["projected_target_met"])
        self.assertEqual(result["source_ids"], (
            "capital-statement-source", "expense-source", "sales-source"))

    def test_customer_profitability_is_source_backed_and_exact(self):
        book = PlanningBook()
        book.add("r1", "customer-1", "customer_revenue", "125.50", date(2026, 1, 1), "source-1")
        book.add("c1", "customer-1", "customer_cost", "25.25", date(2026, 1, 2), "source-2")
        book.add("r2", "customer-2", "customer_revenue", "50.00", date(2025, 12, 31), "source-3")
        self.assertEqual(book.entries[0].source_id, "source-2")
        result = book.customer_profitability(date(2026, 1, 1), date(2026, 1, 31))
        self.assertEqual(result["customer-1"]["profit"], "100.25")
        self.assertEqual(result["customer-1"]["source_ids"], ("source-1", "source-2"))
        self.assertIsInstance(result, MappingProxyType)
        with self.assertRaises(TypeError):
            result["customer-1"]["profit"] = "tampered"

    def test_vendor_forecast_annualizes_spend_to_period_end(self):
        book = PlanningBook()
        book.add("v1", "vendor-1", " vendor_spend ", "50.00", date(2026, 1, 1), "source-1")
        book.add("v2", "vendor-1", "vendor_spend", "25.00", date(2026, 1, 5), "source-2")
        forecast = book.vendor_spending_forecast(date(2026, 1, 1), date(2026, 1, 10), date(2026, 1, 5))
        self.assertEqual(forecast["vendor-1"]["projected_spend"], "150.00")
        self.assertEqual(forecast["vendor-1"]["source_ids"], ("source-1", "source-2"))

    def test_combined_budget_customer_vendor_forecast_persists_with_coverage_sources(self):
        from aera.budgets import BudgetBook, SQLiteBudgetStore
        from aera.planning import SQLitePlanningStore

        with TemporaryDirectory() as directory:
            budget_book = BudgetBook(store=SQLiteBudgetStore(Path(directory) / "budget.sqlite"),
                                     book_id="company-1", create=True)
            budget_book.save("2026-Q1", date(2026, 1, 1), date(2026, 1, 10),
                             {"revenue": "1000", "supplies": "100"}, "budget-source")
            planning = PlanningBook(store=SQLitePlanningStore(Path(directory) / "planning.sqlite"),
                                     book_id="company-1", create=True)
            planning.add("customer-sale", "customer-a", "customer_revenue", "300",
                         date(2026, 1, 2), "invoice-source")
            planning.add("customer-cost", "customer-a", "customer_cost", "100",
                         date(2026, 1, 3), "cost-source")
            planning.add("vendor-bill", "vendor-a", "vendor_spend", "50",
                         date(2026, 1, 4), "vendor-source")
            result = planning.forecast_plan(
                "forecast-q1", date(2026, 1, 1), date(2026, 1, 10), date(2026, 1, 5),
                budget_book=budget_book, budget_id="2026-Q1",
                budget_actuals={"revenue": "300", "supplies": "50"},
                budget_actual_source_ids=("ledger-actuals",),
                coverage_source_ids=("reconciled-through-jan-5",))
            self.assertEqual(result.budget_accounts["revenue"]["projected"], "600")
            self.assertEqual(result.customer_profitability["customer-a"]["profit"], "200")
            self.assertEqual(result.vendor_spending["vendor-a"]["projected_spend"], "100")
            self.assertEqual(result.budget_version, 1)
            self.assertIn("budget-source", result.source_ids)
            self.assertIn("invoice-source", result.source_ids)
            self.assertIn("reconciled-through-jan-5", result.source_ids)
            reopened = PlanningBook(store=SQLitePlanningStore(Path(directory) / "planning.sqlite"),
                                    book_id="company-1")
            saved = reopened.planning_forecasts[0]
            self.assertEqual(saved, result)
            with self.assertRaises(TypeError):
                saved.vendor_spending["vendor-a"]["projected_spend"] = "0"
            budget_book.save("2026-Q1", date(2026, 1, 1), date(2026, 1, 10),
                             {"revenue": "1100", "supplies": "120"}, "budget-source-v2")
            planning.add("customer-sale-2", "customer-a", "customer_revenue", "50",
                         date(2026, 1, 5), "invoice-source-2")
            planning.add("vendor-bill-2", "vendor-a", "vendor_spend", "25",
                         date(2026, 1, 5), "vendor-source-2")
            planning.forecast_plan(
                "forecast-q1-v2", date(2026, 1, 1), date(2026, 1, 10), date(2026, 1, 5),
                budget_book=budget_book, budget_id="2026-Q1",
                budget_actuals={"revenue": "350", "supplies": "45"},
                budget_actual_source_ids=("ledger-actuals-v2",),
                coverage_source_ids=("reconciled-through-jan-5-v2",))
            comparison = planning.compare_planning_forecasts("forecast-q1", "forecast-q1-v2")
            self.assertEqual(comparison["budget_versions"], {"left": 1, "right": 2})
            self.assertEqual(comparison["budget_accounts"]["revenue"]["projected"]["change"], "100")
            self.assertEqual(comparison["customer_profitability"]["customer-a"]["profit"]["change"], "50")
            self.assertEqual(comparison["vendor_spending"]["vendor-a"]["projected_spend"]["change"], "50")
            self.assertIn("reconciled-through-jan-5-v2", comparison["right_source_ids"])
            reopened = PlanningBook(store=SQLitePlanningStore(Path(directory) / "planning.sqlite"),
                                    book_id="company-1")
            self.assertEqual(tuple(item.forecast_id for item in reopened.planning_forecasts),
                             ("forecast-q1", "forecast-q1-v2"))
            self.assertEqual(reopened.compare_planning_forecasts("forecast-q1", "forecast-q1-v2"),
                             comparison)

    def test_combined_forecast_requires_coverage_and_budget_actual_sources(self):
        from aera.budgets import BudgetBook

        budgets = BudgetBook()
        budgets.save("2026", date(2026, 1, 1), date(2026, 1, 10), {"sales": "100"}, "budget")
        planning = PlanningBook()
        planning.add("sale", "customer", "customer_revenue", "10", date(2026, 1, 2), "sale-source")
        args = ("forecast", date(2026, 1, 1), date(2026, 1, 10), date(2026, 1, 5))
        with self.assertRaises(PlanningError):
            planning.forecast_plan(*args, budget_book=budgets, budget_id="2026",
                                   budget_actuals={"sales": "10"},
                                   budget_actual_source_ids=("actuals",))
        with self.assertRaises(PlanningError):
            planning.forecast_plan(*args, budget_book=budgets, budget_id="2026",
                                   budget_actuals={"sales": "10"},
                                   coverage_source_ids=("coverage",))

    def test_duplicate_source_and_invalid_forecast_fail_closed(self):
        book = PlanningBook()
        book.add("v1", "vendor-1", "vendor_spend", "10.00", date(2026, 1, 1), "source-1")
        with self.assertRaises(PlanningError):
            book.add("v2", "vendor-2", "vendor_spend", "10.00", date(2026, 1, 2), "source-1")
        with self.assertRaises(PlanningError):
            book.vendor_spending_forecast(date(2026, 1, 1), date(2026, 1, 10), date(2025, 12, 31))

    def test_benchmarks_retain_source_date_unit_and_comparability_limits(self):
        book = PlanningBook()
        benchmark = book.add_benchmark("b1", "gross-margin", "42.5", "industry-report",
                                       date(2026, 3, 1), "%", "different fiscal years")
        self.assertEqual(benchmark.value, "42.5")
        self.assertEqual(book.benchmarks(metric="gross-margin")[0].comparability_limits,
                         "different fiscal years")
        with self.assertRaises(PlanningError):
            book.add_benchmark("b1", "gross-margin", "43", "other", date(2026, 4, 1), "%", "limits")
        with self.assertRaises(PlanningError):
            book.add_benchmark("b2", "net-margin", "20", "industry-report", date(2026, 4, 1), "%", "limits")

    def test_benchmark_review_persists_sources_dates_units_and_comparability(self):
        from aera.planning import SQLitePlanningStore

        with TemporaryDirectory() as directory:
            path = Path(directory) / "planning.sqlite"
            book = PlanningBook(store=SQLitePlanningStore(path), book_id="company-1", create=True)
            book.add("actual-entry", "company", "customer_revenue", "48.00",
                     date(2026, 3, 31), "actual-report-source")
            book.add_benchmark("gross-margin", "gross-margin", "42.5", "industry-study-2025",
                               date(2025, 12, 1), "%", "different fiscal years; small business sample")
            review = book.review_benchmark(
                "review-1", "gross-margin", actual_value="48.00",
                actual_source_id="actual-report-source", actual_observed_on=date(2026, 3, 31),
                unit="%", reviewed_by="controller", reviewed_on=date(2026, 4, 2),
                comparable=True, comparability_assessment="Same margin definition; periods differ by one quarter.")
            self.assertEqual(review.variance, "5.50")
            self.assertEqual(review.variance_percent, "12.94")
            reopened = PlanningBook(store=SQLitePlanningStore(path), book_id="company-1")
            self.assertEqual(reopened.benchmark_reviews, (review,))
            with self.assertRaises(PlanningError):
                reopened.review_benchmark(
                    "review-2", "gross-margin", actual_value="48", actual_source_id="actual-report-source",
                    actual_observed_on=date(2026, 3, 31), unit="currency", reviewed_by="controller",
                    reviewed_on=date(2026, 4, 2), comparable=True, comparability_assessment="wrong units")
            not_comparable = reopened.review_benchmark(
                "review-2", "gross-margin", actual_value="48", actual_source_id="actual-report-source",
                actual_observed_on=date(2026, 3, 31), unit="%", reviewed_by="controller",
                reviewed_on=date(2026, 4, 2), comparable=False,
                comparability_assessment="Different fiscal-year definition; do not compare numerically.")
            self.assertIsNone(not_comparable.variance)
            self.assertIsNone(not_comparable.variance_percent)

    def test_benchmark_actual_is_derived_from_report_source_rows(self):
        from aera.planning import SQLitePlanningStore

        with TemporaryDirectory() as directory:
            path = Path(directory) / "planning.sqlite"
            book = PlanningBook(store=SQLitePlanningStore(path), book_id="company-1", create=True)
            book.add_benchmark("gross-margin", "gross_margin", "60.00", "industry-study",
                               date(2025, 12, 1), "%", "COGS definitions differ by industry")
            report = ReportEngine().build((
                SourcePosting("sales", "INCOME", "-200.00", date(2026, 3, 5),
                              "sales-ledger-source", "accrual"),
                SourcePosting("cogs", "EXPENSE", "70.00", date(2026, 3, 10),
                              "cogs-ledger-source", "accrual"),
                SourcePosting("rent", "EXPENSE", "30.00", date(2026, 3, 15),
                              "rent-ledger-source", "accrual"),
            ), basis="accrual", generation=17, book_hash="1" * 64,
                period_start=date(2026, 3, 1), period_end=date(2026, 3, 31))
            review = book.review_benchmark_from_report(
                "gross-margin-review", "gross-margin", report, cogs_account_ids=("cogs",),
                reviewed_by="controller", reviewed_on=date(2026, 4, 2), comparable=True,
                comparability_assessment="Same gross-margin definition; source periods reviewed.")
            self.assertEqual(review.actual_value, "65.00")
            self.assertEqual(review.variance, "5.00")
            self.assertEqual(review.variance_percent, "8.33")
            self.assertEqual(review.actual_source_ids,
                             ("cogs-ledger-source", "sales-ledger-source"))
            self.assertEqual(review.calculation_account_ids, ("cogs",))
            self.assertEqual(review.report_basis, "accrual")
            self.assertEqual(review.report_generation, 17)
            reopened = PlanningBook(store=SQLitePlanningStore(path), book_id="company-1")
            self.assertEqual(reopened.benchmark_reviews[0], review)
            reopened.add_benchmark("bad-unit", "gross_margin", "60.00", "industry-study-bad-unit",
                                   date(2025, 12, 1), "currency", "wrong unit fixture")
            with self.assertRaises(PlanningError):
                reopened.review_benchmark_from_report(
                    "wrong-unit-review", "bad-unit", report, cogs_account_ids=("cogs",),
                    reviewed_by="controller", reviewed_on=date(2026, 4, 2), comparable=True,
                    comparability_assessment="This should fail because units differ.")


if __name__ == "__main__":
    unittest.main()
