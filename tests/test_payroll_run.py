import unittest
from decimal import Decimal as D

from aera.payroll import (compute_paycheck, payroll_journal, PayrollRun, PayrollError, reverse_paycheck)


def paycheck():
    return compute_paycheck("E1", "2026-01-15", D("40"), D("20.00"), D("40"), D("1.5"),
                            {"Federal income tax": D("80.00")}, {})


class PayrollRunTests(unittest.TestCase):
    def test_new_run_is_draft_and_cannot_pay_without_approval(self):
        run = PayrollRun("R1", paycheck())
        self.assertEqual(run.status, "draft")
        with self.assertRaises(PayrollError):
            run.mark_paid(by="synthetic-payer")

    def test_approval_requires_a_named_approver_other_than_the_preparer(self):
        run = PayrollRun("R1", paycheck(), prepared_by="alice")
        with self.assertRaises(PayrollError):
            run.approve(by="alice")
        with self.assertRaises(PayrollError):
            run.approve(by="")
        self.assertEqual(run.approve(by="bob").status, "approved")

    def test_approved_run_can_be_paid_once(self):
        paid = PayrollRun("R1", paycheck(), prepared_by="alice").approve(by="bob").mark_paid(by="carol")
        self.assertEqual(paid.status, "paid")
        with self.assertRaises(PayrollError):
            paid.mark_paid(by="carol")

    def test_transitions_do_not_mutate_the_original(self):
        run = PayrollRun("R1", paycheck(), prepared_by="alice")
        run.approve(by="bob")
        self.assertEqual(run.status, "draft")

    def test_reversal_negates_every_line_and_links_the_original(self):
        original = payroll_journal(paycheck())
        rev = reverse_paycheck(original, original_run_id="R1", reason="wrong hours")
        self.assertEqual([l.amount for l in rev.lines], [-l.amount for l in original])
        self.assertEqual(sum((l.amount for l in rev.lines), D("0")), D("0"))
        self.assertEqual((rev.original_run_id, rev.reason), ("R1", "wrong hours"))

    def test_reversal_requires_a_reason(self):
        with self.assertRaises(PayrollError):
            reverse_paycheck(payroll_journal(paycheck()), "R1", reason="")


if __name__ == "__main__":
    unittest.main()
