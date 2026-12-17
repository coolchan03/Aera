import unittest
from decimal import Decimal as D

from aera.payroll import compute_paycheck, payroll_journal, PayrollError


def check(**kw):
    base = dict(employee_id="E1", pay_date="2026-01-15", hours=D("45"), hourly_rate=D("20.00"),
                overtime_threshold=D("40"), overtime_multiplier=D("1.5"),
                withholdings={"Federal income tax": D("100.00")}, deductions={"Health premium": D("25.00")})
    base.update(kw)
    return compute_paycheck(**base)


class PaycheckTests(unittest.TestCase):
    def test_gross_includes_overtime_at_the_supplied_multiplier(self):
        p = check()
        self.assertEqual(p.regular_pay, D("800.00"))
        self.assertEqual(p.overtime_pay, D("150.00"))   # 5h * 20 * 1.5
        self.assertEqual(p.gross, D("950.00"))

    def test_net_is_gross_minus_withholdings_and_deductions(self):
        p = check()
        self.assertEqual(p.net, D("825.00"))

    def test_hours_at_or_below_threshold_have_no_overtime(self):
        self.assertEqual(check(hours=D("40")).overtime_pay, D("0.00"))

    def test_deductions_larger_than_gross_are_rejected(self):
        with self.assertRaises(PayrollError):
            check(withholdings={"X": D("900.00")}, deductions={"Y": D("100.00")})

    def test_float_or_negative_inputs_are_rejected(self):
        with self.assertRaises(PayrollError):
            check(hourly_rate=20.0)
        with self.assertRaises(PayrollError):
            check(hours=D("-1"))
        with self.assertRaises(PayrollError):
            check(withholdings={"X": D("-1")})

    def test_journal_balances_and_records_each_liability(self):
        lines = payroll_journal(check())
        self.assertEqual(sum((l.amount for l in lines), D("0")), D("0"))
        by = {l.account: l.amount for l in lines}
        self.assertEqual(by["Wages Expense"], D("950.00"))
        self.assertEqual(by["Payroll Liability: Federal income tax"], D("-100.00"))
        self.assertEqual(by["Payroll Liability: Health premium"], D("-25.00"))
        self.assertEqual(by["Net Pay Payable"], D("-825.00"))

    def test_amounts_round_to_cents_half_up(self):
        p = check(hours=D("41"), hourly_rate=D("10.03"), overtime_multiplier=D("1.5"), withholdings={}, deductions={})
        self.assertEqual(p.overtime_pay, D("15.05"))  # 1 * 10.03 * 1.5 = 15.045 -> 15.05


if __name__ == "__main__":
    unittest.main()
