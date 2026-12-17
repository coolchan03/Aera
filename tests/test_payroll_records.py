import unittest
from datetime import date
from decimal import Decimal

from aera.payroll_records import (EarningLine, Employee, LiabilityRecord, PayrollRecordError,
                                  validate_payroll_journal)


class EmployeeTests(unittest.TestCase):
    def test_employee_master_requires_id_name_and_start_date(self):
        e = Employee("E-001", "Synthetic Employee", date(2026, 1, 5), "active")
        self.assertEqual(e.status, "active")
        with self.assertRaises(PayrollRecordError):
            Employee("", "x", date(2026, 1, 5), "active")
        with self.assertRaises(PayrollRecordError):
            Employee("E-002", "x", date(2026, 1, 5), "retired")


class EarningLineTests(unittest.TestCase):
    def test_overtime_and_benefit_lines_are_caller_supplied_exact_amounts(self):
        lines = (EarningLine("regular", Decimal("800.00")),
                 EarningLine("overtime", Decimal("150.00")),
                 EarningLine("benefit_employer", Decimal("40.25")))
        self.assertEqual(sum(l.amount for l in lines), Decimal("990.25"))
        with self.assertRaises(PayrollRecordError):
            EarningLine("overtime", 150.0)


class LiabilityAndJournalTests(unittest.TestCase):
    def test_liability_record_keeps_reference_and_exact_amount(self):
        rec = LiabilityRecord("L-1", "Synthetic payable", Decimal("125.50"), date(2026, 1, 31))
        self.assertEqual(rec.amount, Decimal("125.50"))
        with self.assertRaises(PayrollRecordError):
            LiabilityRecord("L-2", "x", Decimal("0"), date(2026, 1, 31))

    def test_balanced_journal_validates_and_is_marked_pending_native(self):
        lines = (("6000", Decimal("100.00")), ("2100", Decimal("-100.00")))
        result = validate_payroll_journal(lines)
        self.assertTrue(result.balanced)
        self.assertEqual(result.posting_status, "pending native")

    def test_unbalanced_or_zero_or_nonexact_journal_is_rejected(self):
        with self.assertRaises(PayrollRecordError):
            validate_payroll_journal((("6000", Decimal("100.00")), ("2100", Decimal("-99.99"))))
        with self.assertRaises(PayrollRecordError):
            validate_payroll_journal((("6000", Decimal("0")), ("2100", Decimal("0"))))
        with self.assertRaises(PayrollRecordError):
            validate_payroll_journal((("6000", 100.0), ("2100", -100.0)))


if __name__ == "__main__":
    unittest.main()
