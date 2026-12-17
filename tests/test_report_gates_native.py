"""Report gates on a company book (M10.03, M11.05, M12.05, M12.06).

Each scenario runs twice: against a ledger double that reports accounts,
transactions and balances in the native worker's shape (32-hex GUIDs, a ROOT
account, template codes), and against the real GnuCash 5.17 runtime when
AERA_RUN_NATIVE=1. Every expected figure is worked out by hand in the comments.
"""
from datetime import date
from decimal import Decimal
from fractions import Fraction
import os
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from aera.ar_ap import ArApBook, SQLiteArApStore
from aera.company import CompanyService
from aera.engine import NativeResult
from aera.models import AccountView, BookView, PostingCommand, SplitInput
from aera.native_reports import build_native_report
from aera.planning import (AccountBalanceObservation, OverheadAllocationBook, PlanningBook,
                           SQLiteOverheadAllocationStore, SQLitePlanningStore)
from aera.reports import ReportEngine
from aera.schedules import AccrualSchedule, PrepaidSchedule, SQLitePrepaidScheduleStore
from aera.storage import CompanyStore


class WorkerShapedLedger:
    """Keeps each company's book as the native worker reports it."""

    def __init__(self):
        self.books = {}

    def _result(self, company_id, payload, transaction_id=None):
        state = self.books[company_id]
        views = tuple(AccountView(item["id"], company_id, "USD", 100, item["type"],
                                  item["placeholder"]) for item in state["accounts"])
        balances = {item["id"]: Fraction(0) for item in state["accounts"]}
        for transaction in state["transactions"]:
            for split in transaction["splits"]:
                balances[split["account_id"]] += Fraction(split["value"]["num"], split["value"]["denom"])
        details = {"accounts": [dict(item) for item in state["accounts"]],
                   "transactions": [dict(item) for item in state["transactions"]],
                   "balances": {key: {"num": value.numerator * (100 // value.denominator),
                                      "denom": 100} for key, value in balances.items()}}
        return NativeResult(payload, BookView(company_id, "USD", 100, views), transaction_id, details)

    def create(self, profile, template):
        root = {"id": uuid4().hex, "code": "", "type": "ROOT", "placeholder": False}
        accounts = [root] + [{"id": uuid4().hex, "code": item.code, "type": item.account_type,
                              "placeholder": item.placeholder} for item in template]
        self.books[profile.company_id] = {"accounts": accounts, "transactions": []}
        return self._result(profile.company_id, b"book:" + profile.company_id.encode("ascii"))

    def inspect(self, payload, metadata):
        return self._result(metadata["company_id"], payload)

    def post(self, payload, metadata, posting):
        transaction_id = uuid4().hex
        self.books[metadata["company_id"]]["transactions"].append({
            "id": transaction_id, "posted_on": str(posting.posted_on), "currency": "USD",
            "description": posting.description,
            "splits": sorted(({"id": uuid4().hex, "account_id": split.account_id, "memo": split.memo,
                               "value": {"num": split.value_minor, "denom": 100}}
                              for split in posting.splits), key=lambda item: item["id"])})
        return self._result(metadata["company_id"], payload + b".", transaction_id)


class ReportGateScenarios:
    def make_engine(self, root):
        raise NotImplementedError

    def company(self, root, name):
        engine = self.make_engine(root)
        service = CompanyService(engine)
        path = root / f"{name}.aera"
        initial = service.create(path, name=f"Synthetic {name} company").read()
        native = engine.inspect(initial.native_payload, initial.metadata)
        accounts = {row["code"]: row["id"] for row in native.details["accounts"] if row["code"]}
        return service, engine, path, initial.metadata["company_id"], accounts

    @staticmethod
    def journal(service, path, company_id, generation, posted_on, description, splits):
        return service.post(path, PostingCommand(
            str(uuid4()), company_id, posted_on, "USD", description,
            tuple(SplitInput(account, amount, memo) for account, amount, memo in splits)),
            expected_generation=generation, actor="report-gate-test", approved=True)

    @staticmethod
    def report(service, engine, path, start, end, basis, **options):
        snapshot = CompanyStore(path).read()
        native = engine.inspect(snapshot.native_payload, snapshot.metadata)
        return build_native_report(snapshot, native, "income_summary", start, end, basis, **options)

    def test_m10_03_accrual_and_cash_reconcile_across_the_year_end(self):
        with self.workspace() as root:
            service, engine, path, company_id, acct = self.company(root, "Basis")
            store = SQLitePrepaidScheduleStore(root / "schedules.sqlite")
            prepaid = PrepaidSchedule("insurance", company_id=company_id, store=store, create=True)
            accrual = AccrualSchedule("supplies", company_id=company_id, store=store, create=True)
            ar = ArApBook(store=SQLiteArApStore(root / "ar.sqlite"), create=True)
            # Dec 20 policy paid 120.00 into prepaid (1200); Dec 31 supplies 250.00 accrued
            # (5100 / 2200); Jan 10 30.00 of the policy released to 5200; Jan 15 100.00 of the
            # supplies bill paid from the bank; Jan 20 a 400.00 cash sale.
            posted = service.post_schedule_entry(
                path, prepaid, entry_id="fund", entry_date=date(2026, 12, 20), kind="addition",
                amount="120.00", source_id="policy-invoice", schedule_account_id=acct["1200"],
                counter_account_id=acct["1010"], expected_generation=0, actor="report-gate-test",
                approved=True)
            posted = service.post_schedule_entry(
                path, accrual, entry_id="accrue", entry_date=date(2026, 12, 31), kind="addition",
                amount="250.00", source_id="supplies-delivery", schedule_account_id=acct["2200"],
                counter_account_id=acct["5100"], expected_generation=posted.generation,
                actor="report-gate-test", approved=True)
            posted = service.post_schedule_entry(
                path, prepaid, entry_id="january", entry_date=date(2027, 1, 10), kind="release",
                amount="30.00", source_id="policy-january", schedule_account_id=acct["1200"],
                counter_account_id=acct["5200"], expected_generation=posted.generation,
                actor="report-gate-test", approved=True, run_id="insurance-2027-01")
            posted = service.post_schedule_entry(
                path, accrual, entry_id="pay", entry_date=date(2027, 1, 15), kind="release",
                amount="100.00", source_id="supplies-payment", schedule_account_id=acct["2200"],
                counter_account_id=acct["1010"], expected_generation=posted.generation,
                actor="report-gate-test", approved=True, run_id="supplies-2027-01")
            self.journal(service, path, company_id, posted.generation, "2027-01-20", "Cash sale",
                         ((acct["1010"], "400.00", "cash sale"), (acct["4100"], "-400.00", "sales")))

            def both(start, end):
                return ReportEngine.reconcile_bases(
                    self.report(service, engine, path, start, end, "accrual"),
                    self.report(service, engine, path, start, end, "cash", ar_ap_book=ar,
                                schedule_books=(prepaid, accrual)))

            december = both(date(2026, 12, 1), date(2026, 12, 31))
            january = both(date(2027, 1, 1), date(2027, 1, 31))
            together = both(date(2026, 12, 1), date(2027, 1, 31))
        # December: accrual expenses the 250.00 delivery; cash expenses nothing, and the
        # policy sits in prepaid on both bases. Gap = the 250.00 unpaid bill.
        self.assertEqual((december["accrual_profit"], december["cash_profit"],
                          december["difference"]), ("-250.00", "0.00", "-250.00"))
        self.assertEqual(december["balance_accounts"],
                         {acct["2200"]: {"accrual": "-250.00", "cash": "0.00", "difference": "-250.00"}})
        # January: accrual 400 - 30 = 370; cash also expenses the 100.00 paid on the
        # supplies bill, 400 - 30 - 100 = 270. Gap = the 100.00 paid down on 2200.
        self.assertEqual((january["accrual_profit"], january["cash_profit"],
                          january["difference"]), ("370.00", "270.00", "100.00"))
        # Both months: -250 + 370 = 120 against 270; the 150.00 still owed explains it.
        self.assertEqual((together["accrual_profit"], together["cash_profit"],
                          together["difference"]), ("120.00", "270.00", "-150.00"))
        self.assertEqual(together["balance_accounts"][acct["2200"]]["difference"], "-150.00")

    def test_m11_05_overhead_allocation_ties_to_the_ledger_report(self):
        with self.workspace() as root:
            service, engine, path, company_id, acct = self.company(root, "Overhead")
            # Jan 5 rent 120.00 into the overhead pool (5100). Reviewed hours: job A 2,
            # job B 1, so A gets 80.00 and B 40.00, 40.0000 per hour each. Job B's share is
            # capitalized to the equipment build (1200); job A's goes to 5200.
            posted = self.journal(service, path, company_id, 0, "2027-01-05", "Rent",
                                  ((acct["5100"], "120.00", "rent"), (acct["1010"], "-120.00", "bank")))
            book = OverheadAllocationBook(store=SQLiteOverheadAllocationStore(root / "overhead.sqlite"),
                                          book_id=company_id, create=True)
            book.define_pool("rent", "Rent", "120.00", "rent-bill")
            book.define_driver("rent", "labor_hours", {"job-a": "2", "job-b": "1"}, "timesheets")
            book.allocate("rent", period_start=date(2027, 1, 1), period_end=date(2027, 1, 31),
                          run_id="jan-rent", targets={"job-a": "hour", "job-b": "hour"})
            targets = {"job-a": acct["5200"], "job-b": acct["1200"]}
            service.post_overhead_allocation(
                path, book, "jan-rent", pool_account_id=acct["5100"], target_account_ids=targets,
                expected_generation=posted.generation, actor="report-gate-test", approved=True)
            report = self.report(service, engine, path, date(2027, 1, 1), date(2027, 1, 31), "accrual")
            reopened = OverheadAllocationBook(
                store=SQLiteOverheadAllocationStore(root / "overhead.sqlite"), book_id=company_id)
            result = reopened.reconcile_report(report, ("jan-rent",), pool_account_id=acct["5100"],
                                               target_account_ids=targets)
            snapshot = CompanyStore(path).read()
            balances = engine.inspect(snapshot.native_payload, snapshot.metadata).details["balances"]
        self.assertEqual(dict(report.trial_balance), {
            acct["5100"]: "0.00", acct["1010"]: "-120.00", acct["5200"]: "80.00", acct["1200"]: "40.00"})
        self.assertEqual({target: (row["ledger_allocated"], row["cost_per_driver_unit"])
                          for target, row in result["targets"].items()},
                         {"job-a": ("80.00", "40.0000"), "job-b": ("40.00", "40.0000")})
        self.assertEqual((result["pools"]["rent"]["source_total"],
                          result["pools"]["rent"]["ledger_relieved"]), ("120.00", "120.00"))
        self.assertEqual(Fraction(balances[acct["5100"]]["num"], balances[acct["5100"]]["denom"]), 0)

    def test_m12_05_and_m12_06_benchmark_and_goals_come_from_the_ledger(self):
        with self.workspace() as root:
            service, engine, path, company_id, acct = self.company(root, "Planning")
            # March: 200.00 cash sale, 70.00 cost of goods (5100), 30.00 rent (5200).
            # Gross margin (200 - 70) / 200 = 65.00% against a 60.00% benchmark: 5.00 points,
            # 5 / 60 = 8.33%. Net profit 200 - 70 - 30 = 100.00 against a 50.00 goal. Bank
            # 200 - 70 - 30 = 100.00 against a 90.00 floor.
            generation = 0
            for day, debit, credit, amount, memo in (
                    ("2027-03-05", "1010", "4100", "200.00", "sale"),
                    ("2027-03-10", "5100", "1010", "70.00", "cost of goods"),
                    ("2027-03-15", "5200", "1010", "30.00", "rent")):
                generation = self.journal(service, path, company_id, generation, day, memo,
                                          ((acct[debit], amount, memo),
                                           (acct[credit], f"-{amount}", memo))).generation
            report = self.report(service, engine, path, date(2027, 3, 1), date(2027, 3, 31), "accrual")
            snapshot = CompanyStore(path).read()
            balance = engine.inspect(snapshot.native_payload, snapshot.metadata).details["balances"][acct["1010"]]
            bank = Fraction(balance["num"], balance["denom"])
            planning = PlanningBook(store=SQLitePlanningStore(root / "planning.sqlite"),
                                    book_id=company_id, create=True)
            planning.add_benchmark("margin", "gross_margin", "60.00", "industry-study",
                                   date(2026, 12, 1), "%", "Same gross-margin definition")
            review = planning.review_benchmark_from_report(
                "margin-review", "margin", report, cogs_account_ids=(acct["5100"],),
                reviewed_by="controller", reviewed_on=date(2027, 4, 2), comparable=True,
                comparability_assessment="Same definition and a full calendar month.")
            planning.define_goal("profit", "March profit", "net_profit", "50.00",
                                 date(2027, 3, 1), date(2027, 3, 31))
            planning.define_goal("bank", "Bank floor", "cash_balance", "90.00",
                                 date(2027, 3, 1), date(2027, 3, 31), account_ids=(acct["1010"],))
            observed = (AccountBalanceObservation(acct["1010"], format(Decimal(bank.numerator) / bank.denominator, ".2f"),
                                                  date(2027, 3, 31), "native-bank-balance"),)
            planning.record_goal_forecast("profit-plan", "profit", report, as_of=date(2027, 3, 31),
                                          projected_amount="120.00", source_ids=("approved-profit-plan",))
            planning.record_goal_forecast("bank-plan", "bank", report, as_of=date(2027, 3, 31),
                                          projected_amount="110.00", source_ids=("approved-bank-plan",),
                                          account_balances=observed)
            portfolio = planning.goal_portfolio_report({
                "profit": {"report": report, "forecast_id": "profit-plan"},
                "bank": {"report": report, "forecast_id": "bank-plan", "account_balances": observed}})
            dashboard = planning.goal_dashboard(portfolio)
            planning.record_goal_review("march-review", dashboard, reviewed_by="controller",
                                        reviewed_on=date(2027, 4, 2), decision="approved")
            reopened = PlanningBook(store=SQLitePlanningStore(root / "planning.sqlite"), book_id=company_id)
        self.assertEqual(bank, 100)
        self.assertEqual((review.actual_value, review.variance, review.variance_percent),
                         ("65.00", "5.00", "8.33"))
        self.assertEqual(review.calculation_account_ids, (acct["5100"],))
        self.assertEqual(len(review.actual_source_ids), 2)
        self.assertEqual(Decimal(portfolio["goals"]["profit"]["actual"]), Decimal("100"))
        self.assertEqual(Decimal(portfolio["goals"]["bank"]["actual"]), Decimal("100"))
        self.assertEqual({row["goal_id"]: row["status"] for row in dashboard["rows"]},
                         {"profit": "met", "bank": "met"})
        self.assertEqual(reopened.benchmark_reviews[0], review)
        self.assertEqual(len(reopened.goal_reviews), 1)


class ReportGateDoubleTests(ReportGateScenarios, unittest.TestCase):
    def workspace(self):
        return _Workspace(None)

    def make_engine(self, root):
        return WorkerShapedLedger()


@unittest.skipUnless(os.environ.get("AERA_RUN_NATIVE") == "1",
    "Native GnuCash build/capability gate is not enabled; this is not a passed integration test.")
class ReportGateNativeTests(ReportGateScenarios, unittest.TestCase):
    def workspace(self):
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        runtime.mkdir(exist_ok=True)
        return _Workspace(runtime)

    def make_engine(self, root):
        from aera.engine import GnuCashEngine
        return GnuCashEngine(Path(os.environ["AERA_GNUCASH_PYTHON"]), root / "stage")


class _Workspace:
    def __init__(self, parent):
        self._folder = tempfile.TemporaryDirectory(prefix="report-gates-", dir=parent)

    def __enter__(self):
        return Path(self._folder.name)

    def __exit__(self, *exc):
        self._folder.cleanup()
        return False


if __name__ == "__main__":
    unittest.main()
