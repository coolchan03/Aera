import unittest
from datetime import date
from decimal import Decimal as D

from aera import payroll_v1 as p, state_withholding, tax_forms


def run(state="TX", **extra):
    employee = p.EmployeeInput(employee_id="E1", name="Synthetic", state=state, salary=None, hourly_rate=D("2.13"),
                               regular_hours=D("40"), overtime_hours=D("0"), pay_periods=52,
                               overtime_threshold=D("40"), overtime_multiplier=D("1.5"), filing_status="single",
                               w4=p.W4Inputs(False, D("0"), D("0"), D("0"), D("0")), prior_ss=D("0"),
                               prior_medicare=D("0"), prior_futa=D("0"), prior_suta=D("0"), **extra)
    return p.employee_result(employee, 2026, p.StateRules(), date(2026, 3, 6))


class Tests(unittest.TestCase):
    def test_dc_withholding(self):
        for day in (date(2026, 3, 6), date(2027, 3, 5)):
            # 52,000 - 4,300 = 47,700: 2,200 + 6.5% of 7,700 = 2,700.50 a year
            self.assertEqual(state_withholding.withholding("DC", D("1000"), 52, {"allowances": 1}, "single", day),
                             D("51.93"))

    def test_tip_credit(self):
        result = run(tips_paid=D("500"))
        self.assertEqual(result.hours, D("40"))
        self.assertEqual(p.result_from_dict(p.result_to_dict(result)).hours, D("40"))
        pay_run = type("Run", (), {"status": "approved", "pay_date": date(2026, 3, 6), "run_id": "1",
                                   "results": (result,)})()
        # 40 x 5.15 = 206.00, cash wage 85.20, so 120.80 of the tips is not creditable
        self.assertEqual(tax_forms.tip_credit([pay_run], 2026),
                         [(date(2026, 3, 6), "Synthetic", D("500.00"), D("379.20"), D("29.01"))])


if __name__ == "__main__":
    unittest.main()
