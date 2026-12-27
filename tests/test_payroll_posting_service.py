"""Saved pay runs: approve, post and retry through CompanyService with a controlled engine (no GnuCash).
The engine records every native post so retries can be counted. Synthetic company and fixtures only."""
from datetime import date
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from aera.company import CompanyService
from aera.engine import NativeEngineError, NativeResult, NativeRuntimeUnavailable
from aera.models import AccountView, BookView
from aera.payroll_posting import PENDING, POSTED, post_saved_pay_run, approve_saved_pay_run
from aera.payroll_run_store import load_pay_runs, save_pay_run
from aera.payroll_v1 import PayrollV1Error, approve_run, run_payroll
from aera.storage import CompanyStore
from test_payroll_v1 import emp, no_tax_confirmed
from test_payroll_posting import COMPANY, TYPES, account_ids

META = {"company_id": COMPANY, "name": "Synthetic payroll company", "currency": "USD", "fraction": 100,
        "template": "business", "fiscal_year_start_month": 1, "protection": "plaintext-development",
        "engine": "test-double-only"}


class ControlledEngine:
    """Controlled test double: a fixed book with the payroll accounts. outcome is a transaction id
    (success) or an exception raised by every post."""

    def __init__(self, accounts, outcome=None):
        self.book = BookView(COMPANY, "USD", 100, tuple(
            AccountView(accounts[key], COMPANY, "USD", 100, kind) for key, kind in TYPES.items()))
        self.outcome = outcome
        self.posts = []

    def inspect(self, payload, metadata):
        return NativeResult(payload, self.book)

    def post(self, payload, metadata, posting):
        self.posts.append(posting.command_id)
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        transaction = self.outcome or uuid4().hex
        return NativeResult(payload + b"+" + transaction.encode("ascii"), self.book, transaction)


class SavedPayrollPostingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "payroll.aera"
        self.store = CompanyStore.create(self.path, META, b"controlled fixture")
        self.accounts = account_ids()
        self.draft = run_payroll("RUN-S1", date(2026, 6, 15), [emp()], "Preparer A", 2026, no_tax_confirmed())
        save_pay_run(self.store, self.draft)

    def tearDown(self):
        self.tmp.cleanup()

    def approve(self):
        return approve_saved_pay_run(CompanyStore(self.path), "RUN-S1", "Approver B")

    def generation(self):
        return CompanyStore(self.path).read().generation

    def post(self, engine, **overrides):
        options = {"expected_generation": self.generation(), "actor": "payroll-test", "approved": True}
        options.update(overrides)
        return post_saved_pay_run(CompanyService(engine) if engine is not None else None, self.path,
                                  "RUN-S1", self.accounts, **options)

    def saved(self):
        return load_pay_runs(CompanyStore(self.path))[0]

    def test_approval_is_saved_and_refused_for_the_preparer(self):
        with self.assertRaisesRegex(PayrollV1Error, "cannot approve their own"):
            approve_saved_pay_run(CompanyStore(self.path), "RUN-S1", "Preparer A")
        self.assertEqual(self.saved().status, "draft")
        self.approve()
        self.assertEqual(self.saved().status, "approved")
        self.assertEqual(self.saved().approver, "Approver B")

    def test_voiding_a_posted_run_posts_one_exact_reversal(self):
        from aera.payroll_posting import void_saved_pay_run
        from aera.postings import read_postings
        self.approve()
        engine = ControlledEngine(self.accounts)
        self.post(engine)
        void_saved_pay_run(CompanyService(engine), self.path, "RUN-S1", reason="Wrong", void_on="2026-06-16",
                           actor="payroll-test")
        self.assertEqual(self.saved().status, "void")
        first, second = read_postings(CompanyStore(self.path))
        self.assertEqual({a: Decimal(v) for a, v in first["splits"]},
                         {a: -Decimal(v) for a, v in second["splits"]})
        self.assertEqual(len(engine.posts), 2)

    def test_draft_run_cannot_be_posted(self):
        engine = ControlledEngine(self.accounts, "a" * 32)
        with self.assertRaisesRegex(PayrollV1Error, "only an approved run"):
            self.post(engine)
        self.assertEqual(engine.posts, [])

    def test_successful_post_is_saved_with_the_native_transaction_id(self):
        self.approve()
        engine = ControlledEngine(self.accounts, "b" * 32)
        result = self.post(engine)
        self.assertEqual((result.journal_status, result.native_transaction_id), (POSTED, "b" * 32))
        saved = self.saved()
        self.assertEqual((saved.journal_status, saved.native_transaction_id), (POSTED, "b" * 32))
        self.assertEqual(len(engine.posts), 1)

    def test_retry_after_success_makes_no_second_transaction(self):
        self.approve()
        engine = ControlledEngine(self.accounts)
        first = self.post(engine)
        second = self.post(engine)
        self.assertEqual(second.native_transaction_id, first.native_transaction_id)
        self.assertEqual(len(engine.posts), 1)

    def test_retry_after_a_lost_run_record_returns_the_same_receipt(self):
        # The native post succeeded but the run record still says pending (saving it was interrupted).
        self.approve()
        engine = ControlledEngine(self.accounts)
        first = self.post(engine)
        run = approve_run(self.draft, "Approver B")
        save_pay_run(CompanyStore(self.path), run)  # the record is rewritten as pending again
        retry = self.post(engine, expected_generation=self.generation())
        self.assertEqual(retry.journal_status, POSTED)
        self.assertEqual(retry.native_transaction_id, first.native_transaction_id)
        self.assertEqual(len(engine.posts), 1)  # the stored receipt is returned before any second native post

    def test_no_native_runtime_leaves_the_run_pending_and_saved_as_pending(self):
        self.approve()
        engine = ControlledEngine(self.accounts, NativeRuntimeUnavailable("no interpreter"))
        result = self.post(engine)
        self.assertEqual((result.journal_status, result.native_transaction_id), (PENDING, ""))
        self.assertEqual(self.saved().journal_status, PENDING)

    def test_no_engine_configured_is_pending_native(self):
        self.approve()
        result = post_saved_pay_run(None, self.path, "RUN-S1", self.accounts, expected_generation=self.generation(),
                                    actor="payroll-test", approved=True)
        self.assertEqual((result.journal_status, result.native_transaction_id), (PENDING, ""))

    def test_pending_then_available_runtime_posts_exactly_once(self):
        self.approve()
        self.post(ControlledEngine(self.accounts, NativeRuntimeUnavailable("down")))
        self.assertEqual(self.saved().journal_status, PENDING)
        engine = ControlledEngine(self.accounts)
        result = self.post(engine)
        self.assertEqual(result.journal_status, POSTED)
        self.post(engine)  # already posted: returned without a native call
        self.assertEqual(len(engine.posts), 1)

    def test_native_failure_is_raised_and_the_saved_run_is_unchanged(self):
        self.approve()
        before = self.saved()
        with self.assertRaises(NativeEngineError):
            self.post(ControlledEngine(self.accounts, NativeEngineError("read-back mismatch")))
        self.assertEqual(self.saved(), before)

    def test_missing_accounts_are_refused_before_any_native_call(self):
        self.approve()
        engine = ControlledEngine(self.accounts)
        partial = {k: v for k, v in self.accounts.items() if k != "net_pay"}
        with self.assertRaisesRegex(PayrollV1Error, "missing journal accounts"):
            post_saved_pay_run(CompanyService(engine), self.path, "RUN-S1", partial,
                               expected_generation=self.generation(), actor="payroll-test", approved=True)
        self.assertEqual(engine.posts, [])
        self.assertEqual(self.saved().journal_status, PENDING)

    def test_posting_without_approval_flag_is_refused_and_nothing_changes(self):
        self.approve()
        engine = ControlledEngine(self.accounts)
        with self.assertRaises(PermissionError):
            self.post(engine, approved=False)
        self.assertEqual(engine.posts, [])
        self.assertEqual(self.saved().journal_status, PENDING)

    def test_unknown_run_id_is_refused(self):
        with self.assertRaisesRegex(PayrollV1Error, "no saved pay run"):
            post_saved_pay_run(None, self.path, "RUN-NOPE", self.accounts, expected_generation=0,
                               actor="payroll-test", approved=True)


if __name__ == "__main__":
    unittest.main()
