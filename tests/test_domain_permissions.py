"""Permission checks inside pure domain write helpers.

Owner mode (no signed-in user and no API request scope) stays allowed for CLI and direct tests.
A signed-in desktop session and an API request scope (set by web handlers) are both enforced.
"""
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from aera import (assets, attachment_store, backup_schedule, bank_file_import, benchmark_store, chart_records,
                  deposit_correction, list_status, loans, party_book, payroll_accounts, payroll_posting,
                  payroll_run_store, payroll_store, postings, security, user_flows)
from aera.assets import Asset
from aera.benchmarks import BenchmarkRecord
from aera.loans import LoanRecord
from aera.storage import CompanyStore

META = {"company_id": "11111111-1111-4111-8111-111111111111", "name": "Synthetic permissions company",
        "currency": "USD", "fraction": 100, "template": "business", "fiscal_year_start_month": 1}


def loan(loan_id="L-1"):
    return LoanRecord(loan_id, "Synthetic loan", Decimal("1000.00"), Decimal("0.05"), 12)


def asset(asset_id="A-1"):
    return Asset(asset_id, "Synthetic asset", "2026-01-01", "2026-01-01", Decimal("100.00"), True,
                 "used in the business", Decimal("100"))


def command(command_id="CMD-1"):
    return SimpleNamespace(command_id=command_id, posted_on="2026-06-01", description="Synthetic posting",
                           splits=())


class DomainPermissionTestBase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.path = self.folder / "Synthetic.aera"
        self.store = CompanyStore.create(self.path, dict(META), b"synthetic native fixture")
        security.sign_out_all()
        self.addCleanup(security.sign_out_all)

    def sign_in(self, role, username="signed-in"):
        security.sign_in(self.path, {"username": username, "role": role})

    def assert_denied(self, call, *args, **kwargs):
        with self.assertRaises(security.AccessDenied):
            call(*args, **kwargs)


class OwnerModeTests(DomainPermissionTestBase):
    def test_owner_mode_still_writes(self):
        loans.save_loan(self.store, loan())
        assets.save_asset(self.store, asset())
        party_book.save_party(self.store, {"kind": "customer", "name": "Synthetic Customer"})
        attachment_store.add_attachment(self.store, "tx-1", "note.txt", b"synthetic bytes")
        benchmark_store.save_benchmark(self.store, BenchmarkRecord(
            "gross_margin", Decimal("42.5"), "percent", "owner-supplied", "2026-06-01", "synthetic"))
        postings.record_posting(self.store, command())
        self.assertEqual([row.loan_id for row in loans.list_loans(self.store)], ["L-1"])
        self.assertEqual([row.asset_id for row in assets.list_assets(self.store)], ["A-1"])
        self.assertEqual([row["name"] for row in party_book.list_parties(self.store)], ["Synthetic Customer"])
        self.assertEqual(len(attachment_store.list_attachments(self.store)), 1)
        self.assertEqual(len(benchmark_store.list_benchmarks(self.store)), 1)
        self.assertEqual(len(postings.read_postings(self.store)), 1)
        self.assertIsNone(security.permit(self.path, "delete"))

    def test_require_store_accepts_store_workspace_and_paths(self):
        self.assertIsNone(security.require_store(self.store, "records"))
        self.assertIsNone(security.require_store(SimpleNamespace(path=self.path), "records"))
        self.assertIsNone(security.require_store(str(self.path), "records"))
        self.assertIsNone(security.require_store(self.path, "records"))
        with self.assertRaises(security.SecurityError):
            security.require_store(object(), "records")


class SignedInRoleTests(DomainPermissionTestBase):
    def test_user_role_may_use_records_and_post_helpers(self):
        self.sign_in("user", "clerk")
        loans.save_loan(self.store, loan())
        party_book.save_party(self.store, {"kind": "vendor", "name": "Synthetic Vendor"})
        attachment_store.add_attachment(self.store, "tx-2", "receipt.txt", b"receipt bytes")
        list_status.set_inactive(self.store, "parties", "party-1")
        postings.record_posting(self.store, command())
        self.assertEqual(len(loans.list_loans(self.store)), 1)
        self.assertIn("party-1", list_status.inactive(self.store, "parties"))
        self.assertEqual(len(postings.read_postings(self.store)), 1)
        self.assertEqual(security.permit(self.path, "post"), "clerk")

    def test_user_role_is_denied_admin_payroll_backup_users_and_account_helpers(self):
        self.sign_in("user", "clerk")
        folder = self.folder / "outside-backups"
        folder.mkdir()
        calls = [
            ("assets in save_chart", chart_records.save_chart, (self.store, [])),
            ("accounts in list_status", list_status.set_inactive, (self.store, "accounts", "acct-1")),
            ("payroll in save_pay_run", payroll_run_store.save_pay_run, (self.store, object())),
            ("payroll in append_entries", payroll_store.append_entries, (self.store, ())),
            ("payroll in set_role", payroll_accounts.set_role, (self.store, "net_pay", "acct-1"), {"actor": "u"}),
            ("payroll in clear_role", payroll_accounts.clear_role, (self.store, "net_pay"), {"actor": "u"}),
            ("payroll in create_missing_accounts", payroll_accounts.create_missing_accounts, (None, self.path),
             {"actor": "u"}),
            ("payroll in approve_saved_pay_run", payroll_posting.approve_saved_pay_run, (self.store, "R-1", "u")),
            ("payroll in post_pay_run", payroll_posting.post_pay_run,
             (None, self.path, object(), {},), {"company_id": "c", "expected_generation": 0, "actor": "u"}),
            ("payroll in post_saved_pay_run", payroll_posting.post_saved_pay_run,
             (None, self.path, "R-1", {}), {"expected_generation": 0, "actor": "u"}),
            ("backup in save_schedule", backup_schedule.save_schedule, (self.store, str(folder))),
            ("backup in run_due_backup", backup_schedule.run_due_backup, (self.store,)),
            ("users in create_user", security.create_user, (self.store, "newuser", "password123")),
            ("users in set_role", security.set_role, (self.store, "newuser", "admin")),
            ("users in set_active", security.set_active, (self.store, "newuser", False)),
        ]
        for label, call, args, *rest in calls:
            kwargs = rest[0] if rest else {}
            with self.subTest(helper=label):
                self.assert_denied(call, *args, **kwargs)
        self.assertEqual(security.user_count(self.store), 0)
        self.assertEqual(payroll_run_store.load_pay_runs(self.store), ())
        self.assertEqual(payroll_store.load_entries(self.store), ())
        self.assertEqual(loans.list_loans(self.store), [])

    def test_manager_may_use_payroll_backup_and_accounts_but_not_users(self):
        self.sign_in("manager", "boss")
        payroll_store.append_entries(self.store, ())
        # No schedule is saved yet, so run_due_backup passes permission and raises its own error.
        with self.assertRaises(backup_schedule.ScheduleError):
            backup_schedule.run_due_backup(self.store, force=False)
        self.assert_denied(security.create_user, self.store, "newuser", "password123")
        list_status.set_inactive(self.store, "accounts", "acct-1")
        self.assertIn("acct-1", list_status.inactive(self.store, "accounts"))

    def test_post_helper_denied_when_role_lacks_post(self):
        with mock.patch.dict(security.ROLE_PERMISSIONS, {"viewer": frozenset({"view"})}):
            self.sign_in("viewer", "viewer1")
            self.assert_denied(postings.record_posting, self.store, command())
            self.assert_denied(loans.save_loan, self.store, loan())
            self.assert_denied(benchmark_store.delete_benchmark, self.store, "metric", "2026-01-01")
            self.assert_denied(deposit_correction.correct_legacy_deposit,
                               self.path, "DEP-1", "command-1", "reason", True)
            self.assert_denied(user_flows.create_invoice_flow, self.path, [])
            self.assert_denied(user_flows.bank_feed_flow, None, self.path,
                               adapter=None, credential=None, consent=None, since="", bank_account_id="",
                               category_account_id="", batch_id="", actor="viewer1")
            self.assertEqual(postings.read_postings(self.store), [])
        with mock.patch.dict(security.ROLE_PERMISSIONS, {"clerk": frozenset({"view", "post"})}):
            security.sign_out_all()
            self.sign_in("clerk", "clerk1")
            postings.record_posting(self.store, command("CMD-2"))
            self.assert_denied(loans.save_loan, self.store, loan())
            self.assertEqual([p["command_id"] for p in postings.read_postings(self.store)], ["CMD-2"])


class RequestScopeTests(DomainPermissionTestBase):
    def test_request_scope_enforces_role_without_a_desktop_session(self):
        with security.request_scope(self.path, "user", "webuser"):
            self.assertEqual(security.permit(self.path, "post"), "webuser")
            self.assertEqual(security.resolve_actor(self.path, "post", "spoofed"), "webuser")
            self.assertEqual(security.effective_role(self.path), "user")
            self.assertEqual(security.current_request(self.path), ("webuser", "user"))
            loans.save_loan(self.store, loan())
            list_status.set_inactive(self.store, "parties", "party-2")
            self.assert_denied(chart_records.save_chart, self.store, [])
            self.assert_denied(payroll_run_store.save_pay_run, self.store, object())
            self.assert_denied(payroll_store.append_entries, self.store, ())
            self.assert_denied(security.create_user, self.store, "newuser", "password123")
            self.assert_denied(list_status.set_inactive, self.store, "accounts", "acct-2")
            self.assert_denied(backup_schedule.run_due_backup, self.store)
        self.assertIsNone(security.current_request(self.path))
        self.assertIsNone(security.permit(self.path, "delete"))
        self.assertIsNone(security.effective_role(self.path))

    def test_request_scope_without_username_requires_an_explicit_actor(self):
        with security.request_scope(self.path, "user", None):
            self.assertIsNone(security.permit(self.path, "post"))
            for actor in ("", "   ", None, "x" * 201):
                with self.subTest(actor=actor), self.assertRaises(security.AccessDenied):
                    security.resolve_actor(self.path, "post", actor)
            self.assertEqual(security.resolve_actor(self.path, "post", "api-user"), "api-user")

    def test_scope_is_path_isolated_nested_and_restored_after_errors(self):
        other = self.folder / "Other.aera"
        CompanyStore.create(other, dict(META), b"other synthetic native fixture")
        with security.request_scope(other, "user", "other-web-user"):
            # A scope for another company path does not restrict this company.
            loans.save_loan(self.store, loan())
        with security.request_scope(self.path, "user", "first"):
            with security.request_scope(self.path, "manager", "second"):
                self.assertEqual(security.effective_role(self.path), "manager")
                self.assertEqual(security.resolve_actor(self.path, "post", "x"), "second")
            self.assertEqual(security.current_request(self.path), ("first", "user"))
            with self.assertRaises(RuntimeError):
                with security.request_scope(self.path, "manager", "third"):
                    raise RuntimeError("synthetic failure")
            self.assertEqual(security.current_request(self.path), ("first", "user"))
        self.assertIsNone(security.current_request(self.path))

    def test_desktop_session_and_request_scope_must_both_allow(self):
        self.sign_in("admin", "desk-admin")
        with security.request_scope(self.path, "user", "webuser"):
            self.assert_denied(payroll_store.append_entries, self.store, ())
            loans.save_loan(self.store, loan())  # both roles have records
        security.sign_out_all()
        self.sign_in("user", "desk-user")
        with security.request_scope(self.path, "admin", "web-admin"):
            self.assert_denied(payroll_store.append_entries, self.store, ())
            # The desktop session decides the actor when both exist.
            self.assertEqual(security.resolve_actor(self.path, "post", "web-admin"), "desk-user")
            self.assertEqual(security.effective_role(self.path), "user")
        security.sign_out_all()
        self.sign_in("manager", "desk-manager")
        with security.request_scope(self.path, "user", "webuser"):
            self.assert_denied(payroll_store.append_entries, self.store, ())  # scope lacks payroll
            self.assert_denied(security.set_active, self.store, "x", False)  # neither has users
        with security.request_scope(self.path, "manager", "webmanager"):
            payroll_store.append_entries(self.store, ())  # both have payroll
            self.assert_denied(security.set_active, self.store, "x", False)  # neither has users

    def test_scope_denials_do_not_write_and_unknown_role_is_refused(self):
        with mock.patch.dict(security.ROLE_PERMISSIONS, {"viewer": frozenset({"view"})}):
            with security.request_scope(self.path, "viewer", "viewer1"):
                self.assert_denied(party_book.save_party, self.store, {"kind": "customer", "name": "Nope"})
                self.assert_denied(attachment_store.add_attachment, self.store, "tx", "x.txt", b"x")
                self.assert_denied(bank_file_import.import_bank_file, self.store, data=b"", fmt="csv",
                                   bank_account_id="", granted_by="")
                self.assert_denied(bank_file_import.save_mapping, self.store, "acct-1", object())
                self.assert_denied(assets.save_asset, self.store, asset())
                self.assertEqual(party_book.list_parties(self.store), [])
                self.assertEqual(attachment_store.list_attachments(self.store), [])
                self.assertEqual(assets.list_assets(self.store), [])
        with self.assertRaises(security.SecurityError):
            with security.request_scope(self.path, "unknown-role", "x"):
                pass
        self.assertIsNone(security.current_request(self.path))

    def test_check_permission_requires_scope_and_explicit_role_both_to_allow(self):
        with security.request_scope(self.path, "user", "webuser"):
            self.assertTrue(security.check_permission(self.path, "post"))
            with self.assertRaises(security.AccessDenied):
                security.check_permission(self.path, "payroll", role="user")
            with self.assertRaises(security.AccessDenied):
                security.check_permission(self.path, "payroll", role="admin")
            with self.assertRaises(security.AccessDenied):
                security.resolve_actor(self.path, "payroll", "admin", role="admin")


class BankReviewGuardTests(unittest.TestCase):
    """Every public write helper in bank_review asks security.permit before it reads or writes records."""

    def test_bank_review_write_helpers_check_permission_first(self):
        from types import SimpleNamespace
        from unittest import mock
        from aera import bank_review
        store = SimpleNamespace(path="/tmp/aera-synthetic-bank-lines.aera")
        calls = (
            (lambda: bank_review.reverse_signs(store), "records"),
            (lambda: bank_review.sync_into_company(store, adapter=None, credential=None, consent=None, since=""),
             "records"),
            (lambda: bank_review.sync_simplefin(store, access_url="https://example.invalid/simplefin",
                                                bank_account_id="a", since="2026-01-01", granted_by="Alex"),
             "reconcile"),
            (lambda: bank_review.sync_simplefin(store, bank_account_id="a", since="2026-01-01",
                                                granted_by="Alex"), "records"),
            (lambda: bank_review.categorise(store, "line", "account", set()), "records"),
            (lambda: bank_review.match(store, "line", "command"), "records"),
            (lambda: bank_review.post_line(store, None, "line", actor="u"), "post"),
            (lambda: bank_review.reverse_import(store, None, "import", reversal_date="2026-01-01", reason="x",
                                                actor="u"), "post"),
            (lambda: bank_review.reconcile_native(store, None, statement_date="2026-01-01", beginning="0",
                                                  ending="0", actor="u"), "reconcile"),
            (lambda: bank_review.reconcile_account(store, "2026-01-01", "0", "0"), "reconcile"),
        )
        for call, action in calls:
            with self.subTest(action=action):
                with mock.patch.object(bank_review.security, "permit",
                                       side_effect=security.AccessDenied("refused")) as permit:
                    with self.assertRaises(security.AccessDenied):
                        call()
                permit.assert_called_once_with(store.path, action)


if __name__ == "__main__":
    unittest.main()
