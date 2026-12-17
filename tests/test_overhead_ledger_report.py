"""Overhead allocation tied to the company-ledger report (M11.05).

A $120.00 January rent bill is posted to the overhead pool account. Reviewed
labor hours are job A 5, job B 3 and job C 1 (9 hours). Worked by hand:

    job A 120 x 5/9 = 66.666... -> 66.67, per hour 66.67 / 5 = 13.3340
    job B 120 x 3/9 = 40.00          , per hour 40.00 / 3 = 13.3333
    job C 120 x 1/9 = 13.333... -> 13.33, per hour 13.33 / 1 = 13.3300
    66.67 + 40.00 + 13.33 = 120.00, so the pool account nets to zero.

A February $30.00 pool split 2:1 by units (job A 20.00, job B 10.00) is posted
and then reversed, so February nets to zero on the ledger and against its source.
"""
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
import unittest

from aera.company import CompanyService
from aera.engine import NativeResult
from aera.models import AccountView, BookView, PostingCommand, SplitInput
from aera.native_reports import build_native_report
from aera.permissions import Role, UserPermissions
from aera.planning import OverheadAllocationBook, PlanningError, SQLiteOverheadAllocationStore

POOL, CASH, JOB_A, JOB_B, JOB_C = ("1" * 32, "2" * 32, "a" * 32, "b" * 32, "c" * 32)
TYPES = {POOL: "EXPENSE", CASH: "BANK", JOB_A: "EXPENSE", JOB_B: "EXPENSE", JOB_C: "EXPENSE"}
JAN_TARGETS = {"job-a": JOB_A, "job-b": JOB_B, "job-c": JOB_C}
FEB_TARGETS = {"job-a": JOB_A, "job-b": JOB_B}


class LedgerEngine:
    """Engine double that keeps one company's posted transactions with split IDs."""

    def __init__(self):
        self.transactions = []

    @staticmethod
    def book(company_id):
        kinds = {"EXPENSE": "EXPENSE", "BANK": "ASSET"}
        return BookView(company_id, "USD", 100, tuple(
            AccountView(account_id, company_id, "USD", 100, kinds[kind])
            for account_id, kind in TYPES.items()))

    def details(self):
        return {"accounts": [{"id": account_id, "type": kind} for account_id, kind in TYPES.items()],
                "transactions": [dict(item) for item in self.transactions]}

    def create(self, profile, _template):
        return NativeResult(b"company", self.book(profile.company_id), details=self.details())

    def inspect(self, payload, metadata):
        return NativeResult(payload, self.book(metadata["company_id"]), details=self.details())

    def post(self, payload, metadata, posting):
        transaction_id = str(uuid4())
        self.transactions.append({
            "id": transaction_id, "posted_on": str(posting.posted_on),
            "splits": [{"id": uuid4().hex, "account_id": split.account_id, "memo": split.memo,
                        "value": {"num": split.value_minor, "denom": 100}}
                       for split in posting.splits]})
        return NativeResult(payload + posting.command_id.encode("ascii"),
                            self.book(metadata["company_id"]), transaction_id, self.details())


class OverheadLedgerReportTests(unittest.TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        root = Path(self.folder.name)
        self.engine = LedgerEngine()
        self.service = CompanyService(self.engine)
        self.path = root / "Overhead.aera"
        company = self.service.create(self.path, name="Overhead ledger test")
        self.company_id = company.read().metadata["company_id"]
        self.permissions = UserPermissions("reviewer", Role.ACCOUNTANT, (self.company_id,))
        self.store_path = root / "overhead.sqlite"
        self.book = OverheadAllocationBook(store=SQLiteOverheadAllocationStore(self.store_path),
                                           book_id=self.company_id, create=True)
        self.generation = 0
        self.post(PostingCommand(str(uuid4()), self.company_id, "2026-01-05", "USD", "January rent",
                                 (SplitInput(POOL, "120.00", "rent bill"),
                                  SplitInput(CASH, "-120.00", "rent paid"))))
        self.book.define_pool("rent", "Rent", "120.00", "rent-bill-jan")
        self.book.define_driver("rent", "labor_hours", {"job-a": "5", "job-b": "3", "job-c": "1"},
                                "reviewed-timesheets-jan")
        self.book.allocate("rent", period_start=date(2026, 1, 1), period_end=date(2026, 1, 31),
                           run_id="jan-rent", targets={target: "hour" for target in JAN_TARGETS})
        self.post_run("jan-rent", JAN_TARGETS)

    def tearDown(self):
        self.folder.cleanup()

    def post(self, command):
        self.service.post(self.path, command, expected_generation=self.generation,
                          actor="reviewer", approved=True, permissions=self.permissions)
        self.generation += 1

    def post_run(self, run_id, targets):
        self.service.post_overhead_allocation(
            self.path, self.book, run_id, pool_account_id=POOL, target_account_ids=targets,
            expected_generation=self.generation, actor="reviewer", approved=True,
            permissions=self.permissions)
        self.generation += 1

    def report(self, start, end):
        snapshot, native = self.service.inspect(self.path, permissions=self.permissions)
        return build_native_report(snapshot, native, "trial_balance", start, end, "accrual")

    def test_ledger_report_ties_each_target_and_pool_back_to_source_total(self):
        report = self.report(date(2026, 1, 1), date(2026, 1, 31))
        self.assertEqual(report.trial_balance, {
            POOL: "0.00", CASH: "-120.00", JOB_A: "66.67", JOB_B: "40.00", JOB_C: "13.33"})
        reopened = OverheadAllocationBook(store=SQLiteOverheadAllocationStore(self.store_path),
                                          book_id=self.company_id)
        result = reopened.reconcile_report(report, ("jan-rent",), pool_account_id=POOL,
                                           target_account_ids=JAN_TARGETS)
        self.assertTrue(result["tied"])
        self.assertEqual({target: (row["ledger_allocated"], row["driver_units"], row["unit"],
                                   row["cost_per_driver_unit"])
                          for target, row in result["targets"].items()}, {
            "job-a": ("66.67", "5", "hour", "13.3340"),
            "job-b": ("40.00", "3", "hour", "13.3333"),
            "job-c": ("13.33", "1", "hour", "13.3300")})
        self.assertEqual(dict(result["pools"]["rent"]), {
            "source_total": "120.00", "ledger_relieved": "120.00", "allocated": "120.00",
            "source_ids": ("rent-bill-jan", "reviewed-timesheets-jan")})
        allocation_tx = self.engine.transactions[1]["id"]
        self.assertEqual(len(result["report_source_ids"]), 4)
        self.assertTrue(all(source.startswith(allocation_tx + ":")
                            for source in result["report_source_ids"]))
        self.assertEqual(result["generation"], report.generation)

    def test_posted_reversal_nets_ledger_and_source_to_zero(self):
        self.book.define_pool("supplies", "Supplies", "30.00", "supplies-bill-feb")
        self.book.define_driver("supplies", "units", {"job-a": "2", "job-b": "1"}, "units-feb")
        self.book.allocate("supplies", period_start=date(2026, 2, 1), period_end=date(2026, 2, 28),
                           run_id="feb-supplies", targets={"job-a": "item", "job-b": "item"})
        self.post_run("feb-supplies", FEB_TARGETS)
        self.book.reverse("feb-supplies", "feb-supplies-reversal", "units-recount-feb")
        self.post_run("feb-supplies-reversal", FEB_TARGETS)
        report = self.report(date(2026, 2, 1), date(2026, 2, 28))
        self.assertEqual(report.trial_balance, {POOL: "0.00", JOB_A: "0.00", JOB_B: "0.00"})
        result = self.book.reconcile_report(
            report, ("feb-supplies", "feb-supplies-reversal"), pool_account_id=POOL,
            target_account_ids=FEB_TARGETS)
        self.assertEqual({target: (row["ledger_allocated"], row["driver_units"])
                          for target, row in result["targets"].items()},
                         {"job-a": ("0.00", "0"), "job-b": ("0.00", "0")})
        self.assertEqual((result["pools"]["supplies"]["source_total"],
                          result["pools"]["supplies"]["ledger_relieved"]), ("0.00", "0.00"))
        february_only = self.book.reconcile_report(
            report, ("feb-supplies",), pool_account_id=POOL, target_account_ids=FEB_TARGETS)
        self.assertEqual(february_only["targets"]["job-a"]["cost_per_driver_unit"], "10.0000")

    def test_rejects_unposted_out_of_period_or_changed_ledger_evidence(self):
        with self.assertRaisesRegex(PlanningError, "missing from the ledger report"):
            self.book.reconcile_report(self.report(date(2026, 2, 1), date(2026, 2, 28)),
                                       ("jan-rent",), pool_account_id=POOL,
                                       target_account_ids=JAN_TARGETS)
        self.book.define_pool("supplies", "Supplies", "30.00", "supplies-bill-feb")
        self.book.define_driver("supplies", "units", {"job-a": "2", "job-b": "1"}, "units-feb")
        self.book.allocate("supplies", period_start=date(2026, 2, 1), period_end=date(2026, 2, 28),
                           run_id="feb-supplies", targets={"job-a": "item", "job-b": "item"})
        january = self.report(date(2026, 1, 1), date(2026, 1, 31))
        with self.assertRaisesRegex(PlanningError, "no saved native ledger receipt"):
            self.book.reconcile_report(january, ("feb-supplies",), pool_account_id=POOL,
                                       target_account_ids=FEB_TARGETS)
        with self.assertRaisesRegex(PlanningError, "different ledger accounts"):
            self.book.reconcile_report(january, ("jan-rent",), pool_account_id=POOL,
                                       target_account_ids={"job-a": JOB_B, "job-b": JOB_A,
                                                           "job-c": JOB_C})
        with self.assertRaisesRegex(PlanningError, "distinct ledger account"):
            self.book.reconcile_report(january, ("jan-rent",), pool_account_id=POOL,
                                       target_account_ids={"job-a": JOB_A, "job-b": JOB_A,
                                                           "job-c": JOB_C})
        self.engine.transactions[1]["splits"][0]["value"]["num"] += 1
        self.engine.transactions[1]["splits"][1]["value"]["num"] -= 1
        with self.assertRaisesRegex(PlanningError, "differ from the posted overhead run"):
            self.book.reconcile_report(self.report(date(2026, 1, 1), date(2026, 1, 31)),
                                       ("jan-rent",), pool_account_id=POOL,
                                       target_account_ids=JAN_TARGETS)


if __name__ == "__main__":
    unittest.main()
