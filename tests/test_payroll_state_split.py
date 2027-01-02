"""One paycheck split between states: each state's share and its own withholding. Synthetic data."""
import unittest
from datetime import date
from decimal import Decimal as D

from aera import payroll_v1 as p, state_withholding, tax_forms
from aera.ui.services import parse_other_states


def worker(**extra):
    return p.EmployeeInput("E1", "Test Worker", "GA", "single", 26, None, D(0), None, D("3000"), D(80), D("1.5"),
                           p.W4Inputs(False, D(0), D(0), D(0), D(0)), **extra)


def run(**extra):
    return p.run_payroll("R1", date(2026, 3, 13), [worker(**extra)], "P", 2026, p.StateRules())


class StateSplitTests(unittest.TestCase):
    def test_each_state_withholds_on_its_own_share(self):
        result = run(other_states=(("NC", "25", None),)).results[0]
        ga, nc = result.state_splits
        self.assertEqual((ga[0], ga[1], nc[0], nc[1]), ("GA", D("2250.00"), "NC", D("750.00")))
        self.assertEqual(ga[2], state_withholding.withholding("GA", D("2250.00"), 26, None, "single",
                                                              date(2026, 3, 13), result.income_tax))
        self.assertEqual(nc[2], state_withholding.withholding("NC", D("750.00"), 26, None, "single",
                                                              date(2026, 3, 13), result.income_tax))
        self.assertEqual(result.state_income_tax, ga[2] + nc[2])
        self.assertEqual(result.state_wages, D("2250.00"))
        whole = run().results[0]
        self.assertEqual(result.net_pay, whole.net_pay + whole.state_income_tax - result.state_income_tax)
        again = p.result_from_dict(p.result_to_dict(result))
        self.assertEqual(again.state_splits, result.state_splits)
        approved = p.approve_run(run(other_states=(("NC", "25", None),)), "A")
        rows = tax_forms.form_w2([approved], "E1")["state_rows"]
        self.assertEqual({row[0]: row[1] for row in rows}, {"GA": D("2250.00"), "NC": D("750.00")})

    def test_bad_splits_are_refused(self):
        for other, message in ((("GA", "10", None),), "twice"), ((("NC", "100", None),), "less than 100"), \
                ((("NC", "60", None), ("SC", "40", None)), "nothing for GA"):
            with self.subTest(message), self.assertRaisesRegex(p.PayrollV1Error, message):
                run(other_states=other)

    def test_the_pay_run_column_reads_codes_percents_and_answers(self):
        self.assertEqual(parse_other_states("nc 25%; sc 10 exemptions=2"),
                         (("NC", "25", None), ("SC", "10", {"exemptions": 2})))
        self.assertEqual(parse_other_states(""), ())
        with self.assertRaises(p.PayrollV1Error):
            parse_other_states("North 25")


if __name__ == "__main__":
    unittest.main()
