"""Reviewer-facing benchmark table and the goal dashboard with sign-off (M12.05, M12.06).

Expected values are worked out by hand in the comments.
"""
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from types import MappingProxyType
import unittest

from aera.planning import AccountBalanceObservation, PlanningBook, PlanningError, SQLitePlanningStore
from aera.reports import ReportEngine, SourcePosting


class BenchmarkReviewReportTests(unittest.TestCase):
    def book(self):
        book = PlanningBook(book_id="company-1")
        book.add("margin-actual", "company", "customer_revenue", "48.00", date(2026, 3, 31), "q1-report")
        book.add("net-actual", "company", "customer_revenue", "8.00", date(2026, 3, 31), "q1-net-report")
        book.add_benchmark("gross-margin", "gross-margin", "42.5", "industry-study-2025",
                           date(2025, 12, 1), "%", "small business sample")
        book.add_benchmark("net-margin", "net-margin", "10", "=HYPERLINK(\"x\")",
                           date(2024, 1, 15), "%", "older survey")
        book.review_benchmark("r1", "gross-margin", actual_value="48.00", actual_source_id="q1-report",
                              actual_observed_on=date(2026, 3, 31), unit="%", reviewed_by="controller",
                              reviewed_on=date(2026, 4, 2), comparable=True,
                              comparability_assessment="Same margin definition")
        book.review_benchmark("r2", "net-margin", actual_value="8.00", actual_source_id="q1-net-report",
                              actual_observed_on=date(2026, 3, 31), unit="%", reviewed_by="controller",
                              reviewed_on=date(2026, 4, 3), comparable=True,
                              comparability_assessment="Same definition, older data")
        book.review_benchmark("r3", "net-margin", actual_value="8.00", actual_source_id="q1-net-report",
                              actual_observed_on=date(2026, 3, 31), unit="%", reviewed_by="owner",
                              reviewed_on=date(2026, 4, 4), comparable=False,
                              comparability_assessment="Survey counts owner pay as profit")
        book.review_benchmark("r4", "gross-margin", actual_value="47.00", actual_source_id="q1-report",
                              actual_observed_on=date(2026, 3, 31), unit="%", reviewed_by="owner",
                              reviewed_on=date(2026, 5, 1), comparable=True,
                              comparability_assessment="Later look")
        return book

    def test_rows_show_sources_dates_units_decisions_and_warnings(self):
        report = self.book().benchmark_review_report(as_of=date(2026, 4, 30))
        # r4 was reviewed after April 30, so it is left out.
        self.assertEqual([row["review_id"] for row in report["rows"]], ["r1", "r2", "r3"])
        first, second, third = report["rows"]
        # 48.00 - 42.5 = 5.50 above; December 1 to March 31 is 30 + 31 + 28 + 31 = 120 days.
        self.assertEqual((first["variance"], first["position"], first["benchmark_age_days"],
                          first["warnings"]), ("5.50", "above", 120, ()))
        # 8.00 - 10 = -2.00 below. 2024-01-15 to 2026-01-15 is 366 + 365 = 731 days,
        # then 16 + 28 + 31 = 75 more to March 31: 806 days, past the 365-day limit.
        self.assertEqual((second["variance"], second["position"], second["benchmark_age_days"]),
                         ("-2.00", "below", 806))
        self.assertEqual(second["warnings"], ("The benchmark is 806 days older than the actual figure.",))
        self.assertEqual((third["position"], third["variance"]), ("not compared", None))
        self.assertEqual(dict(report["summary"]),
                         {"reviews": 3, "comparable": 2, "not_comparable": 1, "with_warnings": 2})
        lines = report["csv"].splitlines()
        self.assertEqual(lines[0], "review_id,metric,unit,benchmark_value,benchmark_source,"
                                   "benchmark_observed_on,benchmark_age_days,actual_value,"
                                   "actual_observed_on,actual_source_ids,report_basis,report_generation,"
                                   "report_book_hash,comparable,comparability_assessment,variance,"
                                   "variance_percent,position,reviewed_by,reviewed_on,warnings")
        # 5.50 / 42.5 = 12.94%. These reviews were not tied to a report, so its three cells are empty.
        self.assertEqual(lines[1], "r1,gross-margin,%,42.5,industry-study-2025,2025-12-01,120,48.00,"
                                   "2026-03-31,q1-report,,,,yes,Same margin definition,5.50,12.94,above,"
                                   "controller,2026-04-02,")
        # A source that looks like a spreadsheet formula is written as text; -2.00 stays a number.
        self.assertIn("\"'=HYPERLINK(\"\"x\"\")\"", lines[2])
        self.assertIn(",-2.00,", lines[2])
        self.assertEqual(len(report["csv_sha256"]), 64)

    def test_hidden_formula_starts_are_written_as_text(self):
        book = PlanningBook(book_id="company-1")
        book.add("actual", "company", "customer_revenue", "8.00", date(2026, 3, 31), "q1")
        # Sources are stored trimmed, so check the full-width signs and the plain ones.
        for index, source in enumerate(("+cmd", "@cmd", "\uff1dSUM(A1)", "\uff20cmd")):
            book.add_benchmark(f"b{index}", f"m{index}", "10", source, date(2026, 1, 1), "%", "test")
            book.review_benchmark(f"r{index}", f"b{index}", actual_value="8.00", actual_source_id="q1",
                                  actual_observed_on=date(2026, 3, 31), unit="%", reviewed_by="owner",
                                  reviewed_on=date(2026, 4, 1), comparable=True,
                                  comparability_assessment="same")
        report = book.benchmark_review_report(as_of=date(2026, 4, 30))
        import csv
        import io
        sources = [row[4] for row in list(csv.reader(io.StringIO(report["csv"])))[1:]]
        self.assertEqual(sources, ["'+cmd", "'@cmd", "'\uff1dSUM(A1)", "'\uff20cmd"])
        only_net = self.book().benchmark_review_report(as_of=date(2026, 12, 31), metric="net-margin")
        self.assertEqual([row["review_id"] for row in only_net["rows"]], ["r2", "r3"])
        with self.assertRaises(PlanningError):
            self.book().benchmark_review_report(as_of="2026-04-30")


class GoalDashboardTests(unittest.TestCase):
    @staticmethod
    def report(source, amount):
        return ReportEngine().build((
            SourcePosting("sale", "INCOME", amount, date(2026, 1, 10), source, "accrual"),
        ), basis="accrual", generation=2, book_hash="f" * 64,
            period_start=date(2026, 1, 1), period_end=date(2026, 1, 31))

    def setup_book(self, book):
        book.define_goal("profit", "January profit", "net_profit", "50", date(2026, 1, 1), date(2026, 1, 31))
        book.define_goal("cash", "Cash floor", "cash_balance", "100", date(2026, 1, 1), date(2026, 1, 31),
                         account_ids=("checking",))
        book.define_goal("services", "Service profit", "net_profit", "30", date(2026, 1, 1), date(2026, 1, 31))
        profit_report, service_report = self.report("sale-1", "-40"), self.report("sale-2", "-20")
        book.record_goal_forecast("profit-forecast", "profit", profit_report, as_of=date(2026, 1, 31),
                                  projected_amount="45", source_ids=("profit-plan",))
        balance = (AccountBalanceObservation("checking", "120", date(2026, 1, 31), "bank-statement"),)
        return book.goal_portfolio_report({
            "profit": {"report": profit_report, "forecast_id": "profit-forecast"},
            "cash": {"report": self.report("sale-3", "-1"), "account_balances": balance},
            "services": {"report": service_report},
        })

    def test_dashboard_orders_goals_by_status_and_keeps_a_reviewer_sign_off(self):
        with TemporaryDirectory() as folder:
            store = SQLitePlanningStore(Path(folder) / "planning.sqlite")
            book = PlanningBook(store=store, book_id="company-1", create=True)
            dashboard = book.goal_dashboard(self.setup_book(book))
            # Profit: 40 of 50 now, 45 projected, so at risk with 10 and 5 to go.
            # Services: 20 of 30 with no forecast. Cash: 120 against a 100 floor, met.
            self.assertEqual([(row["goal_id"], row["status"]) for row in dashboard["rows"]],
                             [("profit", "at_risk"), ("services", "no_forecast"), ("cash", "met")])
            profit = dashboard["rows"][0]
            self.assertEqual((profit["actual"], profit["gap_to_target"], profit["projected"],
                              profit["projected_gap_to_target"], profit["progress_percent"]),
                             ("40", "10", "45", "5", "80.00"))
            self.assertEqual(dict(dashboard["counts"]),
                             {"at_risk": 1, "no_forecast": 1, "on_track": 0, "met": 1})
            self.assertEqual(book.goal_review_status(dashboard)["status"], "unreviewed")
            with self.assertRaisesRegex(PlanningError, "before the figures"):
                book.record_goal_review("g0", dashboard, reviewed_by="controller",
                                        reviewed_on=date(2026, 1, 30), decision="approved")
            with self.assertRaisesRegex(PlanningError, "what needs to change"):
                book.record_goal_review("g0", dashboard, reviewed_by="controller",
                                        reviewed_on=date(2026, 2, 2), decision="changes_requested")
            forged = MappingProxyType({**dashboard, "counts": MappingProxyType({**dashboard["counts"], "met": 3})})
            with self.assertRaisesRegex(PlanningError, "changed after it was built"):
                book.record_goal_review("g0", forged, reviewed_by="controller",
                                        reviewed_on=date(2026, 2, 2), decision="approved")
            book.record_goal_review("g1", dashboard, reviewed_by="controller", reviewed_on=date(2026, 2, 2),
                                    decision="changes_requested", note="Add the February plan for services")
            with self.assertRaisesRegex(PlanningError, "already reviewed"):
                book.record_goal_review("g2", dashboard, reviewed_by="Controller",
                                        reviewed_on=date(2026, 2, 3), decision="approved")
            book.record_goal_review("g2", dashboard, reviewed_by="owner", reviewed_on=date(2026, 2, 3),
                                    decision="approved")
            reopened = PlanningBook(store=SQLitePlanningStore(Path(folder) / "planning.sqlite"),
                                    book_id="company-1")
            self.assertEqual(reopened.goal_reviews, book.goal_reviews)
            status = reopened.goal_review_status(dashboard)
            # The owner approved after the controller asked for changes; the request still stands.
            self.assertEqual(status["status"], "changes_requested")
            self.assertEqual([(item["reviewed_by"], item["decision"]) for item in status["reviews"]],
                             [("controller", "changes_requested"), ("owner", "approved")])
            with self.assertRaisesRegex(PlanningError, "changed after it was built"):
                reopened.goal_review_status(forged)
            # Once a goal is revised, the old dashboard and portfolio can't be signed off.
            reopened.revise_goal("profit", target="45")
            self.assertEqual(reopened.goal_review_status(dashboard)["status"], "stale")
            with self.assertRaisesRegex(PlanningError, "goal changed"):
                reopened.record_goal_review("g3", dashboard, reviewed_by="auditor",
                                            reviewed_on=date(2026, 2, 4), decision="approved")


    def test_a_goal_met_today_with_a_missing_forecast_is_at_risk(self):
        book = PlanningBook(book_id="company-1")
        book.define_goal("cash", "Cash floor", "cash_balance", "100", date(2026, 1, 1), date(2026, 1, 31),
                         account_ids=("checking",))
        report = self.report("sale-1", "-1")
        balance = (AccountBalanceObservation("checking", "120", date(2026, 1, 31), "bank-statement"),)
        book.record_goal_forecast("cash-forecast", "cash", report, as_of=date(2026, 1, 31),
                                  projected_amount="80", source_ids=("cash-plan",),
                                  account_balances=balance)
        portfolio = book.goal_portfolio_report({"cash": {"report": report, "account_balances": balance,
                                                         "forecast_id": "cash-forecast"}})
        # 120 is over the 100 floor today, but the forecast of 80 falls 20 short.
        row = book.goal_dashboard(portfolio)["rows"][0]
        self.assertEqual((row["status"], row["actual"], row["projected"]), ("at_risk", "120", "80"))

    def test_a_malformed_stored_review_is_refused(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "planning.sqlite"
            book = PlanningBook(store=SQLitePlanningStore(path), book_id="company-1", create=True)
            dashboard = book.goal_dashboard(self.setup_book(book))
            book.record_goal_review("g1", dashboard, reviewed_by="owner", reviewed_on=date(2026, 2, 2),
                                    decision="approved")
            payload = book._payload()
            for broken in ({"reviewed_by": "  "}, {"decision": "changes_requested", "note": None},
                           {"goal_revisions": [["profit", 0]]}, {"note": ""}):
                bad = {**payload, "goal_reviews": [{**payload["goal_reviews"][0], **broken}]}
                with self.subTest(broken=broken), self.assertRaisesRegex(PlanningError, "malformed"):
                    PlanningBook(book_id="company-1")._restore(bad)
            twice = {**payload, "goal_reviews": [payload["goal_reviews"][0],
                                                 {**payload["goal_reviews"][0], "review_id": "g2"}]}
            with self.assertRaisesRegex(PlanningError, "malformed"):
                PlanningBook(book_id="company-1")._restore(twice)


if __name__ == "__main__":
    unittest.main()
