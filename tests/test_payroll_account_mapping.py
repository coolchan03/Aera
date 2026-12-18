"""Payroll account mapping and auto-create, through CompanyService with a labelled controlled ledger double
(tests/test_chart_accounts_controlled.py). Not native GnuCash: see tests/test_native_accounts.py for that."""
from datetime import date
import tempfile
import unittest
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from aera.chart_records import read_chart
from aera.company import CompanyService
from aera.company_records import load_state
from aera.payroll_accounts import (PAYROLL_ROLES, PayrollAccountError, clear_role, create_missing_accounts,
                                   posting_accounts, read_mapping, set_role)
from aera.payroll_v1 import PayrollV1Error, approve_run, journal_for_run, run_payroll
from aera.storage import CompanyStore
from test_chart_accounts_controlled import ControlledLedgerEngine
from test_payroll_v1 import emp, no_tax_confirmed


class PayrollMappingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "payroll-map.aera"
        self.service = CompanyService(ControlledLedgerEngine())
        self.service.create(self.path, name="Synthetic payroll company")
        self.store = CompanyStore(self.path)

    def generation(self):
        return CompanyStore(self.path).read().generation

    def new_account(self, name, account_type, command):
        root = read_chart(self.store)["root_id"]
        receipt = self.service.create_account(
            self.path, command_id=str(uuid5(NAMESPACE_URL, command)), name=name, account_type=account_type, parent_id=root,
            expected_generation=self.generation(), actor="test", approved=True)
        return receipt.native_transaction_id  # the account create receipt carries the account id

    def test_auto_create_makes_every_missing_role_with_its_type_and_default_name(self):
        create_missing_accounts(self.service, self.path, actor="setup")
        chart = {a["account_id"]: a for a in read_chart(self.store)["accounts"]}
        mapping = read_mapping(self.store)["roles"]
        self.assertEqual(set(mapping), {r.key for r in PAYROLL_ROLES})
        for role in PAYROLL_ROLES:
            with self.subTest(role=role.key):
                account = chart[mapping[role.key]["account_id"]]
                self.assertEqual(account["account_type"], role.create_type)
                self.assertTrue(account["name"].startswith("Payroll"))

    def test_auto_create_twice_creates_nothing_new(self):
        create_missing_accounts(self.service, self.path, actor="setup")
        before = read_chart(self.store)["accounts"]
        before_mapping = read_mapping(self.store)["roles"]
        self.assertEqual(create_missing_accounts(self.service, self.path, actor="setup"), [])
        self.assertEqual(read_chart(self.store)["accounts"], before)
        self.assertEqual(read_mapping(self.store)["roles"], before_mapping)

    def test_auto_create_never_renames_or_replaces_existing_accounts(self):
        existing = self.new_account("Payroll Gross Wages", "EXPENSE", "cmd-existing-wages")
        before = {a["account_id"]: a for a in read_chart(self.store)["accounts"]}
        create_missing_accounts(self.service, self.path, actor="setup")
        after = {a["account_id"]: a for a in read_chart(self.store)["accounts"]}
        for key, account in before.items():
            self.assertEqual(after[key], account)
        wages = read_mapping(self.store)["roles"]["wages"]["account_id"]
        self.assertNotEqual(wages, existing)
        self.assertEqual(after[wages]["name"], "Payroll Gross Wages (Aera)")

    def test_existing_mapping_is_not_replaced_by_auto_create(self):
        mine = self.new_account("My wages", "EXPENSE", "cmd-my-wages")
        set_role(self.store, "wages", mine, actor="owner", reason="chose my wages account")
        create_missing_accounts(self.service, self.path, actor="setup")
        self.assertEqual(read_mapping(self.store)["roles"]["wages"]["account_id"], mine)

    def test_set_and_read_mapping_and_history(self):
        acct = self.new_account("Wages expense", "EXPENSE", "cmd-wages-1")
        set_role(self.store, "wages", acct, actor="owner", reason="first set")
        mapping = read_mapping(self.store)
        self.assertEqual(mapping["roles"]["wages"]["account_id"], acct)
        self.assertEqual(mapping["history"][-1]["reason"], "first set")

    def test_wrong_account_type_is_rejected_and_nothing_is_saved(self):
        bank_id = self.new_account("Bank", "BANK", "cmd-bank-1")
        with self.assertRaisesRegex(PayrollAccountError, "Gross wages expense.*EXPENSE"):
            set_role(self.store, "wages", bank_id, actor="owner", reason="x")
        self.assertEqual(read_mapping(self.store)["roles"], {})

    def test_unknown_account_is_rejected(self):
        with self.assertRaisesRegex(PayrollAccountError, "not in this company"):
            set_role(self.store, "wages", "a" * 32, actor="owner", reason="x")

    def test_changing_a_mapping_needs_a_reason_and_is_recorded(self):
        a = self.new_account("Wages A", "EXPENSE", "cmd-a")
        b = self.new_account("Wages B", "EXPENSE", "cmd-b")
        set_role(self.store, "wages", a, actor="owner", reason="first")
        with self.assertRaisesRegex(PayrollAccountError, "reason"):
            set_role(self.store, "wages", b, actor="owner", reason="  ")
        set_role(self.store, "wages", b, actor="owner", reason="moved to B")
        last = read_mapping(self.store)["history"][-1]
        self.assertEqual((last["from"], last["to"], last["reason"]), (a, b, "moved to B"))

    def test_unset_role_blocks_posting_and_names_the_role(self):
        for role in PAYROLL_ROLES:
            if role.key != "withholding":
                acct = self.new_account(role.default_name, role.create_type, "cmd-" + role.key)
                set_role(self.store, role.key, acct, actor="owner", reason="setup")
        with self.assertRaisesRegex(PayrollAccountError, "Federal income tax withholding payable"):
            posting_accounts(self.store)

    def test_unset_role_blocks_the_journal_with_the_role_name(self):
        acct = self.new_account("Wages", "EXPENSE", "cmd-clear")
        set_role(self.store, "wages", acct, actor="owner", reason="set")
        clear_role(self.store, "wages", actor="owner", reason="unset for test")
        run = approve_run(run_payroll("RUN-M1", date(2026, 6, 15), [emp()], "Prep", 2026,
                                      no_tax_confirmed()), "Approver")
        partial = {k: v["account_id"] for k, v in read_mapping(self.store)["roles"].items()}
        with self.assertRaisesRegex(PayrollV1Error, "Gross wages expense"):
            journal_for_run(run, partial)

    def test_clear_role_needs_a_reason(self):
        acct = self.new_account("Wages", "EXPENSE", "cmd-clear2")
        set_role(self.store, "wages", acct, actor="owner", reason="set")
        with self.assertRaisesRegex(PayrollAccountError, "reason"):
            clear_role(self.store, "wages", actor="owner", reason="")

    def test_demo_set_up_is_labelled_and_idempotent(self):
        created = create_missing_accounts(None, self.path, actor="setup", demo=True)
        self.assertEqual(len(created), len(PAYROLL_ROLES))
        roles = read_mapping(self.store)["roles"]
        self.assertTrue(all(v["name"].startswith("[DEMO] ") and v["demo"] for v in roles.values()))
        self.assertEqual(create_missing_accounts(None, self.path, actor="setup", demo=True), [])

    def test_mapping_is_saved_in_its_own_records_group(self):
        create_missing_accounts(self.service, self.path, actor="setup")
        self.assertIn("payroll_accounts", load_state(self.store))


if __name__ == "__main__":
    unittest.main()
