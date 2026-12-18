import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

from aera.payroll_flow import PayrollEntry, approve_entry, create_entry, reverse_entry
from aera.payroll_records import EarningLine, Employee
from aera.payroll_store import append_entries, load_entries
from aera.state_slots import STATE_JURISDICTIONS, state_research_status
from aera.storage import CompanyStore
from aera.tax_rules import MISSING, get_year

COMPANY = "11111111-1111-4111-8111-111111111111"
META = {"company_id": COMPANY, "name": "Synthetic company", "currency": "USD", "fraction": 100,
        "template": "business", "fiscal_year_start_month": 1, "protection": "plaintext-development",
        "engine": "test-double-only"}


class FutaCreditReductionTests(unittest.TestCase):
    def test_2026_credit_reduction_state_is_california_from_the_full_form_940_read(self):
        table = get_year(2026)
        self.assertEqual(table.futa_credit_reduction_states, ("CA",))
        self.assertEqual(table.futa_credit_reduction_rates["CA"], Decimal("0.015"))
        self.assertIn("irs_i940_2026_full", table.sources["futa_credit_reduction_states"])
        self.assertIn("irs_f940sa_2026_full", table.sources["futa_credit_reduction_rates"])

    def test_social_security_wage_base_is_confirmed_from_full_pub15_read(self):
        table = get_year(2026)
        self.assertEqual(table.ss_wage_base, Decimal("184500"))
        self.assertNotIn("ss_wage_base", table.unconfirmed)


class StateResearchStatusTests(unittest.TestCase):
    def test_all_fifty_states_and_dc_are_listed_and_unread_values_are_missing(self):
        self.assertEqual(len(STATE_JURISDICTIONS), 51)
        self.assertIn("DC", STATE_JURISDICTIONS)
        status = state_research_status()
        self.assertEqual(len(status), 51)
        self.assertTrue(all(row["withholding_rate"] is MISSING for row in status))
        self.assertTrue(all(row["ui_rate"] is MISSING for row in status))
        self.assertTrue(all(row["ui_wage_base"] is MISSING for row in status))
        self.assertTrue(all(row["status"] == "draft, not verified for filing" for row in status))


class PayrollStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.store = CompanyStore.create(Path(self.tmp.name) / "co.aera", META, b"opaque native fixture v1")

    def tearDown(self):
        self.tmp.cleanup()

    def entry(self):
        emp = Employee("E-001", "Synthetic Employee", date(2026, 1, 5), "active")
        return create_entry("P-1", emp, (EarningLine("regular", Decimal("1000.00")),),
                            {"health": Decimal("50.00")}, 2026, Decimal("100.00"),
                            preparer="prep.user", pay_date=date(2026, 1, 15))

    def test_empty_store_loads_no_entries(self):
        self.assertEqual(load_entries(self.store), ())

    def test_entries_round_trip_through_the_company_file_with_exact_values_and_status(self):
        approved = approve_entry(self.entry(), "approver.user")
        reversed_entry, reversal = reverse_entry(approved, "reviewer.user", "wrong hours")
        append_entries(self.store, (reversed_entry, reversal))
        reopened = CompanyStore(self.store.path)
        loaded = load_entries(reopened)
        self.assertEqual(loaded, (reversed_entry, reversal))
        self.assertEqual([e.status for e in loaded], ["reversed", "approved"])
        self.assertIsInstance(loaded[0].net_pay, Decimal)


if __name__ == "__main__":
    unittest.main()
