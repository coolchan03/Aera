"""Retirement deferral limits, unemployment status and the optional liability accounts. Synthetic data."""
import unittest
from dataclasses import replace
from datetime import date
from decimal import Decimal as D

from aera import tax_forms
from aera.payroll_roles import PAYROLL_ROLES
from aera.payroll_v1 import (EmployeeInput, PayRun, PayrollV1Error, StateRules, W4Inputs, approve_run,
                             employee_result, journal_for_run, result_from_dict, result_to_dict)

W4 = W4Inputs(False, D(0), D(0), D(0), D(0))


def person(**extra):
    values = dict(prior_deferrals=D(0))
    values.update(extra)
    return EmployeeInput("E1", "Test", values.pop("state", "TX"), "single", 26, None, D(0), None, D("2000"), D(40),
                         D("1.5"), W4, **values)


def figure(**extra):
    return employee_result(person(**extra), 2026, StateRules(), date(2026, 6, 5))


class DeferralLimit(unittest.TestCase):
    def test_limit_and_catch_up(self):
        figure(retirement=D("500"), prior_deferrals=D("24000"))
        with self.assertRaisesRegex(PayrollV1Error, "over the limit"):
            figure(retirement=D("500"), roth=D("1"), prior_deferrals=D("24000"))
        figure(retirement=D("500"), prior_deferrals=D("32000"), deferral_catch_up="50")
        figure(retirement=D("500"), prior_deferrals=D("35250"), deferral_catch_up="60")
        with self.assertRaises(PayrollV1Error):
            figure(retirement=D("500"), prior_deferrals=D("16800"), retirement_plan="simple")

    def test_round_trip(self):
        result = figure(retirement=D("100"), prior_deferrals=D("50"), suta_status="exempt: church employer")
        self.assertEqual(result_from_dict(result_to_dict(result)), result)


class UnemploymentStatus(unittest.TestCase):
    def test_needs_a_reason_and_no_rate(self):
        result = figure(suta_status="reimbursing: nonprofit election on file")
        self.assertEqual((result.suta_employer, result.suta_figured), (D("0"), True))
        for bad in ({"suta_status": "exempt"}, {"suta_status": "exempt: x", "suta_rate": D("2.7")}):
            with self.assertRaises(PayrollV1Error):
                figure(**bad)


class OptionalAccounts(unittest.TestCase):
    def journal(self, accounts):
        result = figure(state="AZ")
        run = approve_run(PayRun("R", date(2026, 6, 5), 2026, "P", "draft", "", (result,)), "A")
        return result, dict(journal_for_run(run, accounts).lines)

    def test_split_only_when_mapped(self):
        base = {r.key: r.key for r in PAYROLL_ROLES if r.required}
        result, lines = self.journal(base)
        self.assertEqual(-lines["withholding"], result.income_tax + result.state_income_tax)
        result, split = self.journal({r.key: r.key for r in PAYROLL_ROLES})
        self.assertEqual((-split["withholding"], -split["state_withholding"]),
                         (result.income_tax, result.state_income_tax))
        self.assertEqual(-split["medicare"], 2 * result.medicare_employee)
        self.assertEqual(sum(split.values()), 0)


if __name__ == "__main__":
    unittest.main()


class FormsAndWageDetail(unittest.TestCase):
    def test_schedule_b_adds_to_line_12(self):
        from aera import tax_forms
        runs = []
        for number, day in enumerate((date(2026, 4, 3), date(2026, 4, 17))):
            result = figure()
            if number:
                result = employee_result(person(prior_ss=D(2000), prior_medicare=D(2000), prior_futa=D(2000)), 2026,
                                         StateRules(), day)
            runs.append(approve_run(PayRun(f"R{number}", day, 2026, "P", "draft", "", (result,)), "A"))
        days = tax_forms.schedule_b(runs, 2)
        self.assertEqual(len(days), 2)
        self.assertEqual(sum(days.values()), tax_forms.form_941(runs, 2)["12"])

    def test_1099_with_tax_withheld_is_kept_below_the_threshold(self):
        from aera import tax_forms
        payments = [("V", "2026-02-01", "100")]
        self.assertEqual(tax_forms.nec_totals(payments, {"V"}), {})
        self.assertEqual(tax_forms.nec_totals(payments, {"V"}, withheld={"V"}), {"V": D("100")})
        payee = {key: "1" for key in ("name", "tin", "address", "city", "state", "zip")}
        employer = {"ein": "123456789", "name": "Test", "address": "A", "city": "C", "state": "TX", "zip": "1"}
        data = tax_forms.pdf_1099nec(D("100"), employer, dict(payee, federal_withheld="24"))
        self.assertTrue(data.startswith(b"%PDF"))

    def test_w3_agrees_with_the_quarterly_941s(self):
        from aera import tax_forms
        run = approve_run(PayRun("R", date(2026, 4, 3), 2026, "P", "draft", "", (figure(),)), "A")
        self.assertEqual(set(tax_forms.w3_941_differences([run]).values()), {D("0")})

    def test_1099_box_2_can_be_checked(self):
        from aera import tax_forms
        payee = {key: "1" for key in ("name", "tin", "address", "city", "state", "zip")}
        employer = {"ein": "123456789", "name": "Test", "address": "A", "city": "C", "state": "TX", "zip": "1"}
        self.assertTrue(tax_forms.pdf_1099nec(D("1"), employer, dict(payee, direct_sales="yes")).startswith(b"%PDF"))


class DisabilityCaps(unittest.TestCase):
    def test_new_york_and_hawaii_weekly_maximums(self):
        from aera import state_programs
        def worker(state, wages, periods):
            rows = state_programs.contributions(state, D(wages), D(0), periods=periods)
            return {code: amount for code, amount, _er in rows}
        self.assertEqual(worker("NY", "2000", 26)["NY-DBL"], D("1.20"))
        self.assertEqual(worker("NY", "100", 52)["NY-DBL"], D("0.50"))
        self.assertEqual(worker("HI", "4000", 26)["HI-TDI"], D("15.00"))
        self.assertEqual(worker("HI", "1000", 52)["HI-TDI"], D("5.00"))


class EmployerRatesAndForm940(unittest.TestCase):
    def test_rates_apply_by_date_and_may_not_overlap(self):
        from aera.ui.worksheet_logic import employer_rates
        rows = [["tx", "unemployment", "2.7", "2026-01-01", "2026-06-30"],
                ["TX", "unemployment", "2.5", "2026-07-01", ""]]
        self.assertEqual([str(r[2]) for r in employer_rates(rows)], ["2.7", "2.5"])
        with self.assertRaisesRegex(ValueError, "same days"):
            employer_rates(rows + [["TX", "unemployment", "3", "2026-06-30", ""]])

    def test_940_line_9_when_all_wages_are_exempt_from_state_unemployment(self):
        from aera import tax_forms
        def run(run_id, **extra):
            return approve_run(PayRun(run_id, date(2026, 6, 5), 2026, "P", "draft", "", (figure(**extra),)), "A")
        exempt = tax_forms.form_940([run("R1", suta_status="exempt: state law")])
        self.assertEqual((exempt["9"], exempt["12"]), (D("108.00"), D("120.00")))
        self.assertEqual(tax_forms.form_940([run("R2")])["9"], D("0"))


class BonusTests(unittest.TestCase):
    """Publication 15 section 7: the flat 22% on supplemental wages identified separately."""

    def test_flat_rate_on_the_bonus_only(self):
        def paid(**extra):
            return employee_result(person(state="TX", **extra), 2026, StateRules(), date(2026, 6, 5))
        plain, with_bonus = paid(), paid(bonus=D("1000"))
        self.assertEqual(with_bonus.gross - plain.gross, D("1000"))
        self.assertEqual(with_bonus.income_tax - plain.income_tax, D("220.00"))
        self.assertEqual(with_bonus.fica_wages - plain.fica_wages, D("1000"))

    def test_states_with_unread_bonus_rules_are_refused(self):
        with self.assertRaisesRegex(PayrollV1Error, "bonus withholding"):
            employee_result(person(state="CA", bonus=D("10")), 2026, StateRules(), date(2026, 6, 5))


class NewMexicoTableTests(unittest.TestCase):
    def test_each_row_starts_where_the_one_below_it_ends(self):
        from aera.state_withholding_tables import _NM
        for name, rows in _NM.items():
            for below, row in zip(rows, rows[1:]):
                carried = D(below[2]) + (D(row[0]) - D(below[0])) * D(below[3]) / 100
                self.assertLessEqual(abs(carried - D(row[2])), D("0.05"), (name, row))


class SecondEmployerRateTests(unittest.TestCase):
    def test_rhode_island_and_new_jersey_employer_charges(self):
        def paid(state, rate):
            return employee_result(person(state=state, training_rate=D(rate)), 2026, StateRules(), date(2026, 6, 5))
        ri = paid("RI", "0.21")
        self.assertEqual(ri.training_employer, (ri.suta_wages * D("0.0021")).quantize(D("0.01")))
        self.assertGreater(paid("NJ", "0.5").training_employer, 0)
        with self.assertRaisesRegex(PayrollV1Error, "second employer rate"):
            paid("TX", "0.5")


class WorkersOnTwelfthTests(unittest.TestCase):
    def test_periods_that_include_the_12th_are_counted(self):
        from aera.payroll_v1 import workers_on_12th
        def paid(employee_id, start, end):
            one = replace(person(state="TX", period_start=start, period_end=end), employee_id=employee_id)
            return employee_result(one, 2026, StateRules(), date(2026, 3, 20))
        results = [paid("E1", "2026-03-01", "2026-03-15"), paid("E1", "2026-03-16", "2026-03-31"),
                   paid("E2", "2026-03-13", "2026-03-31")]
        self.assertEqual(workers_on_12th(results, 2026, 3), 1)
        with self.assertRaisesRegex(PayrollV1Error, "both pay period days"):
            paid("E1", "2026-03-01", "")


class OvertimeTests(unittest.TestCase):
    def test_premium_goes_to_box_12_tt_and_programs_to_box_14(self):
        hourly = replace(person(state="CA"), salary=None, hourly_rate=D("20"), regular_hours=D("80"),
                         overtime_hours=D("5"), overtime_threshold=D("80"))
        paid = employee_result(hourly, 2026, StateRules(), date(2026, 6, 5))
        self.assertEqual((paid.gross, paid.overtime_premium), (D("1750.00"), D("50.00")))
        run = approve_run(PayRun("R1", date(2026, 6, 5), 2026, "Preparer", "draft", "", (paid,)), "Approver")
        form = tax_forms.form_w2([run], "E1")
        self.assertEqual(form["12"]["TT"], D("50.00"))
        self.assertEqual(list(form["14"]), ["CA-SDI"])

    def test_a_biweekly_80_hours_is_not_overtime(self):
        from aera.ui.services import _straight_time_hours
        self.assertEqual(_straight_time_hours(D(26)), D("80.00"))
        self.assertEqual(_straight_time_hours(D(52)), D("40.00"))


class LocalTaxTests(unittest.TestCase):
    def test_rate_given_by_the_employer_reaches_w2_boxes_18_to_20(self):
        plain = employee_result(person(state="PA"), 2026, StateRules(), date(2026, 6, 5))
        paid = employee_result(person(state="PA", local_name="Springfield", local_rate=D("1")), 2026,
                               StateRules(), date(2026, 6, 5))
        self.assertEqual((paid.local_tax, plain.net_pay - paid.net_pay), (D("20.00"), D("20.00")))
        self.assertEqual(result_from_dict(result_to_dict(paid)), paid)
        run = approve_run(PayRun("R1", date(2026, 6, 5), 2026, "Preparer", "draft", "", (paid,)), "Approver")
        self.assertEqual(tax_forms.form_w2([run], "E1")["local_rows"], (("Springfield", D("2000.00"), D("20.00")),))
        with self.assertRaisesRegex(PayrollV1Error, "name and its rate"):
            employee_result(person(local_name="X"), 2026, StateRules(), date(2026, 6, 5))


class TipTests(unittest.TestCase):
    def test_tips_are_taxed_and_kept_tips_are_not_paid_again(self):
        def paid(**extra):
            return employee_result(person(state="TX", **extra), 2026, StateRules(), date(2026, 6, 5))
        plain, tipped = paid(), paid(tips_kept=D("100"), tips_paid=D("200"), tip_code="101")
        self.assertEqual((tipped.gross - plain.gross, tipped.tips), (D("300.00"), D("300.00")))
        self.assertLess(tipped.net_pay - plain.net_pay, D("200"))
        run = approve_run(PayRun("R1", date(2026, 6, 5), 2026, "Preparer", "draft", "", (tipped,)), "Approver")
        w2 = tax_forms.form_w2([run], "E1")
        self.assertEqual((w2["7"], w2["3"], w2["12"]["TP"], w2["tip_codes"]),
                         (D("300.00"), D("2000.00"), D("300.00"), ("101",)))
        f941 = tax_forms.form_941([run], 2)
        self.assertEqual((f941["5a"], f941["5b"], f941["5b_tax"]), (D("2000.00"), D("300.00"), D("37.20")))
        self.assertEqual(result_from_dict(result_to_dict(tipped)), tipped)
        journal = journal_for_run(run, {role.key: role.key for role in PAYROLL_ROLES})
        self.assertEqual(dict(journal.lines)["wages"], D("2200.00"))
