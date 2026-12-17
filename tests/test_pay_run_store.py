import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

from aera.ar_ap import ReceivablesBook
from aera.company_records import load_state, update_group
from aera.payroll_run_store import load_pay_runs, save_pay_run
from aera.payroll_v1 import EmployeeInput, StateRules, W4Inputs, approve_run, run_payroll
from aera.storage import CompanyStore

COMPANY = "22222222-2222-4222-8222-222222222222"
META = {"company_id": COMPANY, "name": "Synthetic company", "currency": "USD", "fraction": 100,
        "template": "business", "fiscal_year_start_month": 1, "protection": "plaintext-development",
        "engine": "test-double-only"}
D = Decimal


def run_draft(run_id="RUN-1"):
    emp = EmployeeInput("E-1", "Synthetic Employee", "TX", "single", 26, None, D("0"), None, D("2000.00"),
                        D("40"), D("1.5"), W4Inputs(False, D("0"), D("0"), D("0"), D("0")),
                        (), (), D("0"), D("0"), D("0"))
    rules = StateRules(confirmed={"TX": ("https://example.invalid/synthetic-primary-source", "2026-12-17")})
    return run_payroll(run_id, date(2026, 1, 15), (emp,), "prep.user", 2026, rules)


class PayRunStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "company.aera"
        self.store = CompanyStore.create(self.path, META, b"opaque native fixture v1")

    def tearDown(self):
        self.tmp.cleanup()

    def reopen(self):
        return CompanyStore(self.path)

    def test_draft_then_approval_survive_reopen_with_same_results(self):
        draft = run_draft()
        save_pay_run(self.store, draft)
        approved = approve_run(draft, "approver.user")
        save_pay_run(self.store, approved)
        runs = load_pay_runs(self.reopen())
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0].status, "approved")
        self.assertEqual(runs[0].approver, "approver.user")
        self.assertEqual(runs[0].results, approved.results)
        self.assertEqual(runs[0].pay_date, date(2026, 1, 15))

    def test_pay_runs_keep_other_record_groups_in_the_shared_file(self):
        update_group(self.store, "receivables", ReceivablesBook, lambda g: (g, None))
        save_pay_run(self.store, approve_run(run_draft(), "approver.user"))
        state = load_state(self.reopen())
        self.assertIn("receivables", state)
        self.assertEqual(len(state["pay_runs"]), 1)

    def test_empty_file_has_no_pay_runs(self):
        self.assertEqual(load_pay_runs(self.store), ())


if __name__ == "__main__":
    unittest.main()
