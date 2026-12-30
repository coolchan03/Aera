import unittest
from datetime import date
from decimal import Decimal as D, InvalidOperation

from aera import payroll_v1 as p, tax_forms
from aera.plain_errors import plain


class Tests(unittest.TestCase):
    def test_2027_figures(self):
        employee = p.EmployeeInput(employee_id="E1", name="Synthetic", state="TX", salary=D("1000"),
                                   hourly_rate=None, regular_hours=D("0"), overtime_hours=D("0"), pay_periods=52,
                                   overtime_threshold=D("40"), overtime_multiplier=D("1.5"), filing_status="single",
                                   w4=p.W4Inputs(False, D("0"), D("0"), D("0"), D("0")), prior_ss=D("0"),
                                   prior_medicare=D("0"), prior_futa=D("0"), prior_suta=D("0"))
        result = p.employee_result(employee, 2027, p.StateRules(), date(2027, 1, 15))
        run = type("Run", (), {"status": "approved", "pay_date": date(2027, 1, 15), "run_id": "1",
                               "results": (result,)})()
        lines = tax_forms.form_941([run], 1, year=2027)
        self.assertEqual((lines["2"], lines["5a_tax"], lines["5c_tax"]), (D("1000.00"), D("124.00"), D("29.00")))
        self.assertEqual(tax_forms.form_940([run], year=2027)["8"], D("6.00"))
        self.assertEqual(tax_forms.form_w2([run], "E1", year=2027)["4"], D("62.00"))
        with self.assertRaises(tax_forms.TaxFormError):
            tax_forms.form_941([run], 1)  # no 2026 pay in these runs

    def test_messages_are_plain(self):
        try:
            D("")
        except InvalidOperation as error:
            self.assertEqual(plain(error), "Enter a number in each amount box")
        for bad in (lambda: int(""), lambda: date.fromisoformat("")):
            with self.assertRaises(ValueError) as raised:
                bad()
            self.assertTrue(plain(raised.exception).startswith("Enter "))
        self.assertEqual(plain("name is required"), "name is required")


if __name__ == "__main__":
    unittest.main()
