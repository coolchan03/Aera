import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

from aera.budgets import BudgetBook
from aera.company_records import load_state, update_group
from aera.payroll_flow import approve_entry, create_entry
from aera.payroll_records import EarningLine, Employee
from aera.payroll_store import append_entries, load_entries
from aera.storage import CompanyStore

COMPANY = "11111111-1111-4111-8111-111111111111"
META = {"company_id": COMPANY, "name": "Synthetic company", "currency": "USD", "fraction": 100,
        "template": "business", "fiscal_year_start_month": 1, "protection": "plaintext-development",
        "engine": "test-double-only"}


def entry(entry_id):
    emp = Employee("E-001", "Synthetic Employee", date(2026, 1, 5), "active")
    return create_entry(entry_id, emp, (EarningLine("regular", Decimal("1000.00")),),
                        {"health": Decimal("50.00")}, 2026, Decimal("100.00"),
                        preparer="prep.user", pay_date=date(2026, 1, 15))


class SharedRecordsFileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.path = Path(self.tmp.name) / "shared.aera"
        self.store = CompanyStore.create(self.path, META, b"opaque native fixture v1")

    def tearDown(self):
        self.tmp.cleanup()

    def test_budget_and_payroll_both_survive_reopen_and_payroll_writes_do_not_erase_budget(self):
        budget_book, _saved = BudgetBook().save("Operating", {("6000", "2026-01"): Decimal("1500.00")},
                                                created_by="budget.user", reason="synthetic")
        update_group(self.store, "budgets", BudgetBook, lambda _old: (budget_book, None))
        append_entries(self.store, (entry("P-1"),))
        append_entries(self.store, (approve_entry(entry("P-2"), "approver.user"),))

        reopened = CompanyStore(self.path)
        state = load_state(reopened)
        self.assertEqual(state["budgets"].latest("Operating"), budget_book.latest("Operating"))
        self.assertEqual(state["budgets"].versions, budget_book.versions)
        payroll = load_entries(reopened)
        self.assertEqual([e.entry_id for e in payroll], ["P-1", "P-2"])
        self.assertEqual(payroll[1].status, "approved")
        self.assertIsInstance(payroll[0].net_pay, Decimal)


if __name__ == "__main__":
    unittest.main()
