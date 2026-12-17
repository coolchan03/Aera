"""Payroll journal posting boundary, controlled engine only (fake service, synthetic book).
The real-book counterpart is tests/test_payroll_posting_native.py."""
from datetime import date
from decimal import Decimal
import unittest

from aera.engine import NativeEngineError, NativeRuntimeUnavailable
from aera.models import AccountView, BookView
from aera.payroll_posting import PENDING, POSTED, pay_run_command, post_pay_run
from aera.payroll_v1 import (PayrollV1Error, approve_run, pay_run_from_dict, pay_run_to_dict, run_payroll)
from aera.validation import validate_posting
from test_payroll_v1 import emp, no_tax_confirmed

COMPANY = "11111111-1111-4111-8111-111111111111"
TYPES = {"wages": "EXPENSE", "employer_tax": "EXPENSE", "benefit": "EXPENSE", "withholding": "LIABILITY",
         "fica": "LIABILITY", "futa": "LIABILITY", "deductions": "LIABILITY", "benefit_payable": "LIABILITY",
         "net_pay": "BANK"}


def account_ids():
    return {key: format(index + 1, "032x") for index, key in enumerate(TYPES)}


def approved_run():
    run = run_payroll("RUN-1", date(2026, 6, 15), [emp()], "Preparer A", 2026, no_tax_confirmed())
    return approve_run(run, "Approver B")


class FakeReceipt:
    def __init__(self, transaction_id):
        self.native_transaction_id = transaction_id


class RecordingService:
    def __init__(self, outcome):
        self.outcome = outcome
        self.calls = []

    def post(self, path, command, *, expected_generation, actor, approved=False, **_):
        self.calls.append((path, command, expected_generation, actor, approved))
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return FakeReceipt(self.outcome)


class PayrollPostingTests(unittest.TestCase):
    def setUp(self):
        self.accounts = account_ids()
        self.run = approved_run()

    def book(self):
        accounts = tuple(AccountView(self.accounts[key], COMPANY, "USD", 100, kind)
                         for key, kind in TYPES.items())
        return BookView(COMPANY, "USD", 100, accounts)

    def test_command_is_balanced_dated_and_has_a_stable_id(self):
        first = pay_run_command(self.run, self.accounts, COMPANY)
        second = pay_run_command(self.run, self.accounts, COMPANY)
        self.assertEqual(first.command_id, second.command_id)
        self.assertEqual(first.posted_on, "2026-06-15")
        total = sum((Decimal(split.value) for split in first.splits), Decimal("0"))
        self.assertEqual(total, Decimal("0"))
        self.assertEqual(Decimal(next(s.value for s in first.splits if s.account_id == self.accounts["net_pay"])),
                         -self.run.results[0].net_pay)

    def test_command_passes_the_common_posting_validator(self):
        command = pay_run_command(self.run, self.accounts, COMPANY)
        validated = validate_posting(command, self.book())
        self.assertEqual(validated.company_id, COMPANY)

    def test_unapproved_run_is_not_posted(self):
        draft = run_payroll("RUN-2", date(2026, 6, 15), [emp()], "Preparer A", 2026, no_tax_confirmed())
        service = RecordingService("unused")
        with self.assertRaises(PayrollV1Error):
            post_pay_run(service, "x.aera", draft, self.accounts, company_id=COMPANY,
                         expected_generation=0, actor="payroll-test", approved=True)
        self.assertEqual(service.calls, [])

    def test_missing_native_runtime_keeps_the_pending_native_marker(self):
        service = RecordingService(NativeRuntimeUnavailable("no interpreter"))
        result = post_pay_run(service, "x.aera", self.run, self.accounts, company_id=COMPANY,
                              expected_generation=0, actor="payroll-test", approved=True)
        self.assertEqual(result.journal_status, PENDING)
        self.assertEqual(result.native_transaction_id, "")
        self.assertEqual(result.status, "approved")
        self.assertEqual(len(service.calls), 1)

    def test_successful_native_post_marks_the_run_posted_and_passes_approval(self):
        transaction_id = "b" * 32
        service = RecordingService(transaction_id)
        result = post_pay_run(service, "x.aera", self.run, self.accounts, company_id=COMPANY,
                              expected_generation=3, actor="payroll-test", approved=True)
        self.assertEqual(result.journal_status, POSTED)
        self.assertEqual(result.native_transaction_id, transaction_id)
        _, command, generation, actor, approved = service.calls[0]
        self.assertEqual((generation, actor, approved), (3, "payroll-test", True))
        self.assertEqual(command, pay_run_command(self.run, self.accounts, COMPANY))

    def test_native_failure_is_raised_and_the_run_is_not_marked(self):
        service = RecordingService(NativeEngineError("read-back mismatch"))
        with self.assertRaises(NativeEngineError):
            post_pay_run(service, "x.aera", self.run, self.accounts, company_id=COMPANY,
                         expected_generation=0, actor="payroll-test", approved=True)
        self.assertEqual(self.run.journal_status, PENDING)

    def test_missing_journal_account_is_refused_before_any_post(self):
        partial = {key: value for key, value in self.accounts.items() if key != "net_pay"}
        service = RecordingService("unused")
        with self.assertRaisesRegex(PayrollV1Error, "missing journal accounts"):
            post_pay_run(service, "x.aera", self.run, partial, company_id=COMPANY,
                         expected_generation=0, actor="payroll-test", approved=True)
        self.assertEqual(service.calls, [])

    def test_marker_and_transaction_survive_the_record_round_trip(self):
        posted = pay_run_from_dict(pay_run_to_dict(self.run))
        self.assertEqual(posted.journal_status, PENDING)
        data = pay_run_to_dict(self.run)
        data["journal_status"], data["native_transaction_id"] = POSTED, "c" * 32
        loaded = pay_run_from_dict(data)
        self.assertEqual((loaded.journal_status, loaded.native_transaction_id), (POSTED, "c" * 32))

    def test_records_written_before_the_marker_load_as_pending(self):
        data = pay_run_to_dict(self.run)
        del data["journal_status"], data["native_transaction_id"]
        self.assertEqual(pay_run_from_dict(data).journal_status, PENDING)


if __name__ == "__main__":
    unittest.main()
