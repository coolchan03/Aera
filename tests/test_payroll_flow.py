import unittest
from datetime import date
from decimal import Decimal

from aera.payroll_flow import (PayrollFlowError, PayrollEntry, approve_entry, correct_entry,
                               create_entry, entry_journal, reverse_entry)
from aera.payroll_records import EarningLine, Employee

ACCOUNTS = {
    "wages": "6000 Wages expense",
    "employer_tax": "6100 Employer payroll tax expense",
    "benefit": "6200 Benefit expense",
    "withholding": "2100 Employee withholding payable",
    "fica": "2110 FICA payable",
    "futa": "2120 FUTA payable",
    "deductions": "2130 Employee deductions payable",
    "net_pay": "2140 Net pay payable",
    "benefit_payable": "2150 Benefits payable",
}
EMP = Employee("E-001", "Synthetic Employee", date(2026, 1, 5), "active")


def make(entry_id="P-1", income_tax=Decimal("100.00"), earnings=None, deductions=None,
         preparer="prep.user"):
    return create_entry(entry_id, EMP, earnings or (EarningLine("regular", Decimal("1000.00")),),
                        deductions or {"health": Decimal("50.00")}, 2026, income_tax,
                        preparer=preparer, pay_date=date(2026, 1, 15))


class PayrollFlowTests(unittest.TestCase):
    def test_entry_computes_taxes_net_pay_and_management_cost(self):
        e = make()
        self.assertEqual(e.gross, Decimal("1000.00"))
        self.assertEqual(e.ss_employee, Decimal("62.00"))
        self.assertEqual(e.futa_employer, Decimal("6.00"))
        self.assertEqual(e.net_pay, Decimal("773.50"))
        self.assertEqual(e.status, "draft")

    def test_journal_is_balanced_and_pending_native_only_after_approval(self):
        e = make()
        with self.assertRaises(PayrollFlowError):
            entry_journal(e, ACCOUNTS)
        approved = approve_entry(e, "approver.user")
        result = entry_journal(approved, ACCOUNTS)
        self.assertTrue(result.balanced)
        self.assertEqual(result.posting_status, "pending native")
        self.assertEqual(sum(a for _, a in result.lines), Decimal("0"))

    def test_preparer_cannot_approve_and_approver_must_be_named(self):
        e = make(preparer="prep.user")
        with self.assertRaises(PayrollFlowError):
            approve_entry(e, "prep.user")
        with self.assertRaises(PayrollFlowError):
            approve_entry(e, " ")
        self.assertEqual(approve_entry(e, "approver.user").approver, "approver.user")

    def test_inactive_employee_and_overdeduction_are_rejected(self):
        inactive = Employee("E-002", "Synthetic", date(2026, 1, 5), "inactive")
        with self.assertRaises(PayrollFlowError):
            create_entry("P-2", inactive, (EarningLine("regular", Decimal("10")),), {}, 2026,
                         Decimal("0"), preparer="p", pay_date=date(2026, 1, 15))
        with self.assertRaises(PayrollFlowError):
            make(income_tax=Decimal("2000.00"), deductions={})

    def test_employer_benefit_is_expense_and_balances(self):
        e = approve_entry(make(earnings=(EarningLine("regular", Decimal("1000.00")),
                                         EarningLine("benefit_employer", Decimal("40.25")))), "approver")
        result = entry_journal(e, ACCOUNTS)
        self.assertTrue(result.balanced)
        self.assertIn((ACCOUNTS["benefit"], Decimal("40.25")), result.lines)


class ReversalAndCorrectionTests(unittest.TestCase):
    def test_reversal_negates_the_journal_and_marks_original_reversed(self):
        e = approve_entry(make(), "approver")
        original = entry_journal(e, ACCOUNTS).lines
        reversed_entry, reversal = reverse_entry(e, "reviewer.user", "wrong hours")
        self.assertEqual(reversed_entry.status, "reversed")
        self.assertEqual(reversal.kind, "reversal")
        self.assertEqual(reversal.reversal_of, e.entry_id)
        reversal_lines = entry_journal(reversal, ACCOUNTS).lines
        self.assertEqual(reversal_lines, tuple((a, -v) for a, v in original))

    def test_only_approved_entries_reverse_and_reversal_needs_reason(self):
        with self.assertRaises(PayrollFlowError):
            reverse_entry(make(), "reviewer", "reason")
        e = approve_entry(make(), "approver")
        with self.assertRaises(PayrollFlowError):
            reverse_entry(e, "reviewer", " ")
        reversed_entry, _ = reverse_entry(e, "reviewer", "reason")
        with self.assertRaises(PayrollFlowError):
            reverse_entry(reversed_entry, "reviewer", "again")

    def test_correction_reverses_and_creates_a_new_draft_with_new_inputs(self):
        e = approve_entry(make(income_tax=Decimal("100.00")), "approver")
        reversed_entry, reversal, replacement = correct_entry(e, "reviewer", "tax input wrong",
                                                              new_income_tax=Decimal("80.00"),
                                                              preparer="prep.two")
        self.assertEqual(replacement.status, "draft")
        self.assertEqual(replacement.income_tax, Decimal("80.00"))
        self.assertTrue(entry_journal(approve_entry(replacement, "approver"), ACCOUNTS).balanced)

    def test_round_trip_serialization_keeps_exact_values(self):
        e = approve_entry(make(), "approver")
        restored = PayrollEntry.from_dict(e.to_dict())
        self.assertEqual(restored, e)
        self.assertIsInstance(restored.net_pay, Decimal)


if __name__ == "__main__":
    unittest.main()
