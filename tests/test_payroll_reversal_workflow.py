"""Posted payroll reversal, correction and liability payment workflow tests.
Controlled engine only (not GnuCash); synthetic company and data.
"""
from datetime import date
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest

from aera.company import CompanyService
from aera.payroll_posting import (PENDING, POSTED, approve_saved_pay_run, correct_saved_pay_run,
                                  liability_payment_command, post_liability_payment, post_saved_pay_run,
                                  reverse_saved_pay_run)
from aera.payroll_run_store import load_all_pay_runs, load_pay_runs, save_pay_run
from aera.payroll_summary import yearly_summary
from aera.payroll_v1 import (EmployeeInput, PayrollV1Error, W4Inputs, approve_run, employee_result,
                             run_payroll)
from aera.storage import CompanyStore
from aera.tax_forms import w2_rows
from test_payroll_posting import TYPES, account_ids
from test_payroll_posting_service import ControlledEngine, META
from test_payroll_v1 import emp, no_tax_confirmed


class PayrollReversalWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "payroll.aera"
        self.store = CompanyStore.create(self.path, META, b"controlled fixture")
        self.accounts = account_ids()
        self.draft = run_payroll("RUN-S1", date(2026, 6, 15), [emp()], "Preparer A", 2026,
                                 no_tax_confirmed())
        save_pay_run(self.store, self.draft)
        self.engine = ControlledEngine(self.accounts, "b" * 32)

    def generation(self):
        return CompanyStore(self.path).read().generation

    def approve(self, run_id="RUN-S1", approver="Approver B"):
        return approve_saved_pay_run(CompanyStore(self.path), run_id, approver)

    def post_original(self):
        self.approve()
        return post_saved_pay_run(CompanyService(self.engine), self.path, "RUN-S1", self.accounts,
                                  expected_generation=self.generation(), actor="payroll-test",
                                  approved=True)

    def test_reversal_posts_exact_negative_and_archives_both_runs(self):
        original = self.post_original()
        self.assertEqual(original.journal_status, POSTED)
        self.assertEqual(len(self.engine.posts), 1)
        done, reversal = reverse_saved_pay_run(
            CompanyService(self.engine), self.path, "RUN-S1", self.accounts, actor="Reviewer C",
            reason="Wrong hours", expected_generation=self.generation(), approved=True)
        self.assertEqual(done.status, "reversed")
        self.assertEqual(done.reversed_by, "RUN-S1-R")
        self.assertEqual((reversal.run_id, reversal.kind, reversal.reversal_of),
                         ("RUN-S1-R", "reversal", "RUN-S1"))
        self.assertEqual(reversal.journal_status, POSTED)
        self.assertEqual(reversal.results[0].gross, -original.results[0].gross)
        self.assertEqual(reversal.results[0].net_pay, -original.results[0].net_pay)
        self.assertEqual(len(self.engine.posts), 2)
        self.assertEqual(load_pay_runs(CompanyStore(self.path)), ())
        all_runs = load_all_pay_runs(CompanyStore(self.path))
        self.assertEqual({run.run_id for run in all_runs}, {"RUN-S1", "RUN-S1-R"})
        self.assertEqual(yearly_summary(CompanyStore(self.path), 2026)["totals"]["run_count"], 0)
        self.assertEqual(w2_rows(CompanyStore(self.path), 2026)["rows"], [])

    def test_reversal_needs_original_posted_and_different_approver_and_reason(self):
        with self.assertRaises(PayrollV1Error):
            reverse_saved_pay_run(CompanyService(self.engine), self.path, "RUN-S1", self.accounts,
                                  actor="Reviewer C", reason="Not posted yet",
                                  expected_generation=self.generation(), approved=True)
        self.assertEqual(self.engine.posts, [])
        self.assertEqual(load_pay_runs(CompanyStore(self.path))[0].status, "draft")
        self.post_original()
        posts = len(self.engine.posts)
        for actor, message in (("Preparer A", "preparer"), ("Approver B", "different approver")):
            with self.subTest(actor=actor):
                with self.assertRaises(PayrollV1Error) as raised:
                    reverse_saved_pay_run(CompanyService(self.engine), self.path, "RUN-S1",
                                          self.accounts, actor=actor, reason="Wrong hours",
                                          expected_generation=self.generation(), approved=True)
                self.assertIn(message, str(raised.exception))
                self.assertEqual(len(self.engine.posts), posts)
        with self.assertRaises(PayrollV1Error):
            reverse_saved_pay_run(CompanyService(self.engine), self.path, "RUN-S1", self.accounts,
                                  actor="Reviewer C", reason=" ",
                                  expected_generation=self.generation(), approved=True)
        self.assertEqual(len(self.engine.posts), posts)

    def test_reversal_is_idempotent_and_reversed_run_cannot_be_posted_again(self):
        self.post_original()
        reverse_saved_pay_run(CompanyService(self.engine), self.path, "RUN-S1", self.accounts,
                              actor="Reviewer C", reason="Wrong hours",
                              expected_generation=self.generation(), approved=True)
        posts = len(self.engine.posts)
        with self.assertRaises(PayrollV1Error):
            reverse_saved_pay_run(CompanyService(self.engine), self.path, "RUN-S1", self.accounts,
                                  actor="Reviewer C", reason="Again",
                                  expected_generation=self.generation(), approved=True)
        with self.assertRaises(PayrollV1Error):
            post_saved_pay_run(CompanyService(self.engine), self.path, "RUN-S1", self.accounts,
                               expected_generation=self.generation(), actor="payroll-test",
                               approved=True)
        self.assertEqual(len(self.engine.posts), posts)

    def changed_result(self, extra_withholding):
        w4 = W4Inputs(False, Decimal("0"), Decimal("0"), Decimal("0"), Decimal(extra_withholding))
        return employee_result(emp(w4=w4), 2026, no_tax_confirmed())

    def test_correction_posts_reversal_and_saves_linked_draft_replacement(self):
        original = self.post_original()
        replacement_results = (self.changed_result("10.00"),)
        done, reversal, replacement = correct_saved_pay_run(
            CompanyService(self.engine), self.path, "RUN-S1", self.accounts, actor="Reviewer C",
            reason="Tax input corrected", expected_generation=self.generation(), approved=True,
            replacement_results=replacement_results, preparer="Preparer D")
        self.assertEqual(done.status, "replaced")
        self.assertEqual((done.reversed_by, done.replaced_by), ("RUN-S1-R", "RUN-S1-C"))
        self.assertEqual((replacement.run_id, replacement.kind, replacement.status),
                         ("RUN-S1-C", "correction", "draft"))
        self.assertEqual(replacement.replaces_run_id, "RUN-S1")
        self.assertEqual(replacement.results[0].income_tax, Decimal("166.15"))
        self.assertEqual(replacement.journal_status, PENDING)
        self.assertEqual(reversal.native_transaction_id, "b" * 32)
        self.assertEqual([run.run_id for run in load_pay_runs(CompanyStore(self.path))], ["RUN-S1-C"])
        self.assertEqual({run.run_id for run in load_all_pay_runs(CompanyStore(self.path))},
                         {"RUN-S1", "RUN-S1-R", "RUN-S1-C"})
        self.assertEqual(original.status, "approved")  # the earlier object is immutable

    def test_correction_replacement_can_be_approved_and_posted_then_forms_use_only_it(self):
        self.post_original()
        replacement_results = (self.changed_result("10.00"),)
        _, _, replacement = correct_saved_pay_run(
            CompanyService(self.engine), self.path, "RUN-S1", self.accounts, actor="Reviewer C",
            reason="Tax input corrected", expected_generation=self.generation(), approved=True,
            replacement_results=replacement_results, preparer="Preparer D")
        with self.assertRaises(PayrollV1Error):
            approve_saved_pay_run(CompanyStore(self.path), "RUN-S1-C", "Preparer D")
        approve_saved_pay_run(CompanyStore(self.path), "RUN-S1-C", "Approver E")
        posted = post_saved_pay_run(CompanyService(self.engine), self.path, "RUN-S1-C",
                                    self.accounts, expected_generation=self.generation(),
                                    actor="payroll-test", approved=True)
        self.assertEqual(posted.journal_status, POSTED)
        summary = yearly_summary(CompanyStore(self.path), 2026)
        self.assertEqual(summary["totals"]["run_count"], 1)
        self.assertEqual(summary["totals"]["income_tax"], Decimal("166.15"))
        rows = w2_rows(CompanyStore(self.path), 2026)["rows"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["boxes"]["2"], Decimal("166.15"))
        self.assertEqual(rows[0]["run_count"], 1)
        self.assertEqual(len(replacement.results), 1)

    def test_correction_with_employees_uses_run_payroll_and_needs_reason(self):
        self.post_original()
        with self.assertRaises(PayrollV1Error):
            correct_saved_pay_run(CompanyService(self.engine), self.path, "RUN-S1", self.accounts,
                                  actor="Reviewer C", reason=" ", expected_generation=self.generation(),
                                  approved=True, replacement_employees=[emp()],
                                  replacement_rules=no_tax_confirmed())
        done, _, replacement = correct_saved_pay_run(
            CompanyService(self.engine), self.path, "RUN-S1", self.accounts, actor="Reviewer C",
            reason="Re-run after hours fix", expected_generation=self.generation(), approved=True,
            replacement_employees=[emp(w4=W4Inputs(False, Decimal("0"), Decimal("0"),
                                                   Decimal("0"), Decimal("5.00")))],
            replacement_rules=no_tax_confirmed(), preparer="Preparer D")
        self.assertEqual(done.status, "replaced")
        self.assertEqual(replacement.results[0].income_tax, Decimal("161.15"))

    def test_correction_refusals_before_any_native_post(self):
        with self.assertRaises(PayrollV1Error):
            correct_saved_pay_run(CompanyService(self.engine), self.path, "RUN-S1", self.accounts,
                                  actor="Reviewer C", reason="x", expected_generation=self.generation(),
                                  approved=True, replacement_results=(emp(),))
        self.assertEqual(self.engine.posts, [])
        self.post_original()
        posts = len(self.engine.posts)
        with self.assertRaises(PayrollV1Error):
            correct_saved_pay_run(CompanyService(self.engine), self.path, "RUN-S1", self.accounts,
                                  actor="Reviewer C", reason="x", expected_generation=self.generation(),
                                  approved=True)
        self.assertEqual(len(self.engine.posts), posts)
        self.assertEqual([run.run_id for run in load_pay_runs(CompanyStore(self.path))], ["RUN-S1"])


class LiabilityPaymentTests(unittest.TestCase):
    def test_command_debits_liability_and_credits_bank_and_posts(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "payroll.aera"
        store = CompanyStore.create(path, META, b"controlled fixture")
        accounts = account_ids()
        engine = ControlledEngine(accounts, "c" * 32)
        command = liability_payment_command(
            "PAY-1", META["company_id"], posted_on="2026-07-15", amount="500.00",
            liability_account_id=accounts["withholding"], bank_account_id=accounts["net_pay"],
            description="Payroll withholding payment")
        self.assertEqual(sum(Decimal(split.value) for split in command.splits), Decimal("0"))
        self.assertEqual(Decimal(command.splits[0].value), Decimal("500.00"))
        self.assertEqual(Decimal(command.splits[1].value), Decimal("-500.00"))
        self.assertEqual(command.command_id,
                         liability_payment_command(
                             "PAY-1", META["company_id"], posted_on="2026-07-15", amount="500.00",
                             liability_account_id=accounts["withholding"],
                             bank_account_id=accounts["net_pay"],
                             description="Payroll withholding payment").command_id)
        receipt = post_liability_payment(
            CompanyService(engine), path, "PAY-1", posted_on="2026-07-15", amount="500.00",
            liability_account_id=accounts["withholding"], bank_account_id=accounts["net_pay"],
            description="Payroll withholding payment",
            expected_generation=store.read().generation, actor="payroll-test", approved=True)
        self.assertEqual(receipt.native_transaction_id, "c" * 32)
        self.assertEqual(len(engine.posts), 1)

    def test_liability_payment_refuses_bad_amounts_same_account_and_missing_engine(self):
        accounts = account_ids()
        bad = [
            dict(amount="0"), dict(amount="-5"), dict(amount="1.005"), dict(amount="x"),
            dict(posted_on="2026-13-40"), dict(liability_account_id=accounts["net_pay"]),
            dict(description=" "), dict(payment_id=""),
        ]
        for index, changes in enumerate(bad):
            with self.subTest(changes=changes):
                values = dict(payment_id="PAY-2", company_id=META["company_id"],
                              posted_on="2026-07-15", amount="500.00",
                              liability_account_id=accounts["withholding"],
                              bank_account_id=accounts["net_pay"], description="Synthetic payment")
                values.update(changes)
                with self.assertRaises(PayrollV1Error):
                    liability_payment_command(values.pop("payment_id"), values.pop("company_id"), **values)
        with self.assertRaises(PayrollV1Error):
            post_liability_payment(None, Path("/tmp/x.aera"), "PAY-3", posted_on="2026-07-15",
                                   amount="1.00", liability_account_id=accounts["withholding"],
                                   bank_account_id=accounts["net_pay"], description="Synthetic",
                                   expected_generation=0, actor="payroll-test", approved=True)


if __name__ == "__main__":
    unittest.main()
