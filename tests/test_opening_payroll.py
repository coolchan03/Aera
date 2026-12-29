import unittest
from datetime import date
from decimal import Decimal as D

from aera import tax_forms
from aera.opening_payroll import opening_runs


def row(day="2026-03-31", wages="30000", ss="1860.00", medicare="435.00", employee="E1"):
    return [day, employee, "Test", "TX", wages, "0", "0", "1000", "3000", "0", ss, medicare, "0"]


class OpeningPayrollTests(unittest.TestCase):
    def test_annual_forms_include_the_opening_totals(self):
        runs = opening_runs([row(), row("2026-06-30")])
        w2 = tax_forms.form_w2(runs, "E1")
        self.assertEqual((w2["1"], w2["2"], w2["3"], w2["12"]["D"]), (D("58000"), D("6000"), D("60000"), D("2000")))
        self.assertEqual(tax_forms.form_940(runs)["7"], D("7000"))

    def test_withholding_that_cannot_match_the_wages_is_refused(self):
        with self.assertRaisesRegex(ValueError, "social security"):
            opening_runs([row(ss="100.00")])

    def test_wage_base_carries_across_rows(self):
        runs = opening_runs([row(wages="150000", ss="9300.00", medicare="2175.00"),
                             row("2026-06-30", wages="50000", ss="2139.00", medicare="725.00")])
        self.assertEqual(runs[1].results[0].prior_ss, D("150000"))
        self.assertEqual(runs[1].pay_date, date(2026, 6, 30))


class SavedScreenTests(unittest.TestCase):
    """Each worksheet screen's record type must be registered, or saving it fails."""

    def test_every_sheet_group_can_be_stored(self):
        from aera import records_store
        from aera.ui import worksheet_logic
        groups = {cls.group for cls in vars(worksheet_logic).values()
                  if isinstance(cls, type) and issubclass(cls, worksheet_logic.Sheet) and getattr(cls, "group", None)}
        self.assertIn("employer_rates", groups)
        self.assertEqual(groups - set(records_store.GROUP_CODECS), set())


class DelawareScheduleTests(unittest.TestCase):
    def test_frequency_and_due_dates(self):
        from types import SimpleNamespace as N
        from aera.payroll_deposits import delaware_frequency, delaware_withholding
        self.assertEqual([delaware_frequency(v) for v in (None, D("6020"), D("33460"), D("33460.01"))],
                         ["monthly", "quarterly", "monthly", "eighth-monthly"])
        runs = [N(status="approved", pay_date=date(2026, 3, 6),
                  results=(N(state="DE", state_income_tax=D("100")),))]
        self.assertEqual(delaware_withholding(runs)[0][2], date(2026, 4, 15))
        self.assertEqual(delaware_withholding(runs, D("100"))[0][2], date(2026, 4, 30))
        end, _amount, due = delaware_withholding(runs, D("50000"))[0]
        self.assertEqual((end, due), (date(2026, 3, 7), date(2026, 3, 11)))
