"""401(k) deferrals, cafeteria plan deductions and employer match: wages, journal, stub and forms.

Treatment: IRS Pub. 15 section 15 (401(k) deferrals exempt from income tax withholding, taxable for Social
Security, Medicare and FUTA); PA REV-415 and NJ-WT for those states.
"""
import io
import unittest
from dataclasses import replace
from datetime import date
from decimal import Decimal as D

from aera import tax_forms
from aera.pay_stubs import stub_lines
from aera.payroll_v1 import (EmployeeInput, PayrollV1Error, StateRules, W4Inputs, approve_run, employee_result,
                             journal_for_run, pay_run_from_dict, pay_run_to_dict, run_payroll, state_wages)
from tests.test_tax_forms import EMPLOYER

W4 = W4Inputs(False, D(0), D(0), D(0), D(0))


def person(state="TX", **change):
    base = EmployeeInput("E1", "Synthetic Person", state, "single", 26, None, D(0), None, D("4000"), D("40"), D("1.5"), W4,
                         hsa_coverage="self")
    return replace(base, **change)


def result(**change):
    return employee_result(person(**change), 2026, StateRules(), date(2026, 6, 5))


class BenefitTests(unittest.TestCase):
    def test_401k_lowers_income_tax_but_not_social_security_medicare_or_futa(self):
        plain, saver = result(), result(retirement=D("400"))
        self.assertEqual(saver.ss_employee, D("248.00"))
        self.assertEqual((saver.ss_employee, saver.medicare_employee, saver.futa_employer),
                         (plain.ss_employee, plain.medicare_employee, plain.futa_employer))
        self.assertEqual(saver.income_tax, result(salary=D("3600")).income_tax)
        self.assertLess(saver.income_tax, plain.income_tax)
        self.assertEqual(saver.net_pay, plain.net_pay - D("400") + (plain.income_tax - saver.income_tax))

    def test_health_insurance_lowers_all_of_them(self):
        health = result(pretax=(("health", D("400")),))
        self.assertEqual(health.ss_employee, D("223.20"))
        self.assertEqual(health.income_wages, D("3600"))

    def test_pennsylvania_and_new_jersey_differ(self):
        amounts = (D("4000"), D("300"), D("400"))
        self.assertEqual([state_wages(s, *amounts) for s in ("PA", "NJ", "OH")], [D("3700"), D("3600"), D("3300")])
        self.assertEqual(result(state="PA", retirement=D("400")).state_income_tax, result(state="PA").state_income_tax)

    def test_match_costs_the_employer_only_and_the_journal_balances(self):
        run = approve_run(run_payroll("R", date(2026, 6, 5), [person(retirement=D("400"), employer_match=D("200"))],
                                      "Preparer", 2026, StateRules()), "Approver")
        self.assertEqual(run.results[0].net_pay, result(retirement=D("400")).net_pay)
        names = {k: k for k in ("wages", "employer_tax", "withholding", "fica", "futa", "deductions", "net_pay")}
        with self.assertRaisesRegex(PayrollV1Error, "Employer benefits expense"):
            journal_for_run(run, names)
        lines = dict(journal_for_run(run, dict(names, benefits="benefits")).lines)
        self.assertEqual((lines["benefits"], lines["deductions"], sum(lines.values())), (D("200"), D("-600"), D(0)))
        self.assertEqual(pay_run_from_dict(pay_run_to_dict(run)), run)
        stub = stub_lines(run.results[0], run, (date(2026, 5, 20), date(2026, 6, 2)), "1")
        self.assertIn("401(k) contribution 400.00", stub)

    def test_a_run_saved_before_401k_reads_as_zero(self):
        run = run_payroll("R", date(2026, 6, 5), [person()], "Preparer", 2026, StateRules())
        saved = pay_run_to_dict(run)
        for row in saved["results"]:
            del row["retirement"], row["employer_match"]
        self.assertEqual(pay_run_from_dict(saved), run)

    def test_forms_show_the_two_wage_amounts_and_code_d(self):
        from pypdf import PdfReader
        run = approve_run(run_payroll("R", date(2026, 6, 5), [person(state="PA", retirement=D("400"))], "Preparer",
                                      2026, StateRules()), "Approver")
        w2 = tax_forms.form_w2([run], "E1")
        self.assertEqual((w2["1"], w2["3"], w2["5"], w2["12D"], w2["16"]),
                         (D("3600"), D("4000"), D("4000"), D("400"), D("4000")))
        f941 = tax_forms.form_941([run], 2)
        self.assertEqual((f941["2"], f941["5a"]), (D("3600"), D("4000")))
        self.assertEqual(tax_forms.form_940([run])["7"], D("4000"))
        person_info = {"ssn": "000-00-0000", "first": "Synthetic", "last": "Person", "address": "1 Test St",
                       "city": "Testville", "state": "PA", "zip": "00000"}
        page = PdfReader(io.BytesIO(tax_forms.pdf_w2(w2, EMPLOYER, person_info))).pages[0]
        values = {str(a.get_object().get("/T")): str(a.get_object().get("/V")) for a in page["/Annots"]}
        self.assertEqual((values["f2_20[0]"], values["f2_21[0]"], values["c2_3[0]"], values["c2_2[0]"] == "/1"),
                         ("D", "400.00", "/1", False))

    def test_more_than_the_pay_is_refused(self):
        with self.assertRaisesRegex(PayrollV1Error, "exceed gross pay"):
            result(retirement=D("4000.01"))


class PlanAndHsaTests(unittest.TestCase):
    AMOUNTS = (D("4000"), D("300"), D("400"), D("100"))  # gross, cafeteria, retirement, HSA

    def test_each_state_that_differs(self):
        got = {s: state_wages(s, *self.AMOUNTS, "403b") for s in ("OH", "PA", "NJ", "CA")}
        self.assertEqual(got, {"OH": D("3200"), "PA": D("3600"), "NJ": D("4000"), "CA": D("3300")})
        self.assertEqual(state_wages("NJ", *self.AMOUNTS, "401k"), D("3600"))

    def test_hsa_and_simple_on_the_paycheck_and_w2(self):
        saver = result(retirement=D("400"), retirement_plan="simple", hsa=D("100"))
        plain = result()
        self.assertEqual(plain.ss_employee - saver.ss_employee, D("6.20"))  # only the HSA lowers Social Security
        self.assertEqual(saver.income_wages, D("3500"))
        run = approve_run(run_payroll("R", date(2026, 6, 5), [person(retirement=D("400"), retirement_plan="403b",
                                      hsa=D("100"))], "Preparer", 2026, StateRules()), "Approver")
        self.assertEqual(tax_forms.form_w2([run], "E1")["12"], {"E": D("400"), "W": D("100")})
        self.assertEqual(pay_run_from_dict(pay_run_to_dict(run)), run)
        stub = stub_lines(run.results[0], run, (date(2026, 5, 20), date(2026, 6, 2)), "1")
        self.assertIn("403(b) contribution 400.00", stub)
        self.assertIn("HSA contribution 100.00", stub)
        info = {"ssn": "000-00-0000", "first": "Synthetic", "last": "Person", "address": "1 Test St",
                "city": "Testville", "state": "TX", "zip": "00000"}
        from pypdf import PdfReader
        page = PdfReader(io.BytesIO(tax_forms.pdf_w2(tax_forms.form_w2([run], "E1"), EMPLOYER, info))).pages[0]
        values = {str(a.get_object().get("/T")): str(a.get_object().get("/V")) for a in page["/Annots"]}
        self.assertEqual([values[f"f2_{n}[0]"] for n in (20, 21, 22, 23)], ["E", "400.00", "W", "100.00"])

    def test_an_unknown_plan_is_refused(self):
        with self.assertRaisesRegex(PayrollV1Error, "401k, 403b or simple"):
            result(retirement=D("1"), retirement_plan="ira")


class RothAndEmployerHsaTests(unittest.TestCase):
    """2026 General Instructions for Forms W-2 and W-3: designated Roth deferrals are in boxes 1, 3 and 5 and go
    in box 12 as AA (401(k)), BB (403(b)) or S (SIMPLE IRA); all employer HSA contributions go in box 12 as W."""

    def test_roth_lowers_only_net_pay(self):
        plain, roth = result(), result(roth=D("300"))
        self.assertEqual((roth.income_tax, roth.ss_employee, roth.income_wages, roth.fica_wages),
                         (plain.income_tax, plain.ss_employee, plain.income_wages, plain.fica_wages))
        self.assertEqual(roth.net_pay, plain.net_pay - D("300"))

    def test_employer_hsa_costs_the_employer_and_shows_as_code_w(self):
        plain, covered = result(), result(employer_hsa=D("50"), hsa=D("100"))
        self.assertEqual(covered.net_pay, result(hsa=D("100")).net_pay)
        self.assertEqual(covered.income_tax, result(hsa=D("100")).income_tax)
        run = approve_run(run_payroll("R", date(2026, 6, 5), [person(retirement=D("400"), roth=D("300"),
                                                                     hsa=D("100"), employer_hsa=D("50"))],
                                      "Preparer", 2026, StateRules()), "Approver")
        w2 = tax_forms.form_w2([run], "E1")
        # Box 1: 4,000 - 100 HSA - 400 traditional = 3,500 (the 300 Roth stays in); box 12 D 400, AA 300,
        # W 100 + 50 = 150.
        self.assertEqual((w2["1"], w2["12"]), (D("3500"), {"AA": D("300"), "D": D("400"), "W": D("150")}))
        names = {k: k for k in ("wages", "employer_tax", "withholding", "fica", "futa", "deductions", "net_pay",
                                "benefits")}
        lines = dict(journal_for_run(run, names).lines)
        # Withheld or owed to the plans: 400 + 300 + 100 from pay, 50 from the employer.
        self.assertEqual((lines["benefits"], lines["deductions"], sum(lines.values())), (D("50"), D("-850"), D(0)))
        self.assertEqual(pay_run_from_dict(pay_run_to_dict(run)), run)
        stub = stub_lines(run.results[0], run, (date(2026, 5, 20), date(2026, 6, 2)), "1")
        self.assertIn("Roth 401(k) contribution 300.00", stub)
        self.assertIn("Employer HSA contribution 50.00 (not deducted from pay)", stub)
        roth_only = approve_run(run_payroll("R2", date(2026, 6, 5), [person(roth=D("200"), retirement_plan="403b")],
                                            "Preparer", 2026, StateRules()), "Approver")
        self.assertEqual(tax_forms.form_w2([roth_only], "E1")["12"], {"BB": D("200")})

    def test_employer_hsa_in_state_wages_withholding_and_w2(self):
        # CA and NJ include employer HSA in state wages; PA excludes it (evidence/hsa-state-sources-2026.json).
        base = (D("4000"), D("0"), D("0"), D("0"), "401k")
        self.assertEqual(state_wages("CA", *base, employer_hsa=D("50")), D("4050"))
        self.assertEqual(state_wages("NJ", *base, employer_hsa=D("50")), D("4050"))
        self.assertEqual(state_wages("PA", *base, employer_hsa=D("50")), D("4000"))
        self.assertEqual(state_wages("OH", *base, employer_hsa=D("50")), D("4000"))
        self.assertGreater(result(state="CA", employer_hsa=D("50")).state_income_tax,
                           result(state="CA").state_income_tax)
        self.assertGreater(result(state="NJ", employer_hsa=D("50")).state_income_tax,
                           result(state="NJ").state_income_tax)
        self.assertEqual(result(state="PA", employer_hsa=D("50")).state_income_tax,
                         result(state="PA").state_income_tax)
        # W-2 box 16 follows state wages; the employee's cafeteria HSA stays out only in PA.
        for state, expected in (("CA", D("4050")), ("NJ", D("4050")), ("PA", D("3900"))):
            run = approve_run(run_payroll("R", date(2026, 6, 5), [person(state=state, hsa=D("100"),
                                                                         employer_hsa=D("50"))],
                                          "Preparer", 2026, StateRules()), "Approver")
            self.assertEqual(tax_forms.form_w2([run], "E1")["16"], expected, state)
        # California unemployment wages include employee and employer HSA amounts (EDD DE 231TP).
        ca = result(state="CA", employer_hsa=D("50"), suta_rate=D("3.4"))
        pa = result(state="PA", employer_hsa=D("50"), suta_rate=D("3.4"))
        self.assertEqual((ca.suta_employer, pa.suta_employer), (D("137.70"), D("136.00")))
        with self.assertRaisesRegex(PayrollV1Error, "negative"):
            result(roth=D("-1"))


class HsaLimitTests(unittest.TestCase):
    """2026 limits: $4,400 self-only, $8,750 family (Rev. Proc. 2025-19), plus $1,000 at 55 or older."""

    def test_the_year_limit_counts_employee_and_employer_amounts(self):
        # 4,000 already this year + 300 employee + 100 employer = 4,400: exactly the self-only limit.
        self.assertEqual(result(hsa=D("300"), employer_hsa=D("100"), prior_hsa=D("4000")).hsa, D("300.00"))
        with self.assertRaisesRegex(PayrollV1Error, r"to 4400.01, over the 2026 limit of 4400.00 \(400.00 is left\)"):
            result(hsa=D("300.01"), employer_hsa=D("100"), prior_hsa=D("4000"))
        # Family 8,750 plus 1,000 catch-up = 9,750.
        self.assertEqual(result(hsa=D("750"), prior_hsa=D("9000"), hsa_coverage="family", hsa_catch_up=True).hsa,
                         D("750.00"))
        with self.assertRaisesRegex(PayrollV1Error, "over the 2026 limit of 8750.00"):
            result(hsa=D("751"), prior_hsa=D("8000"), hsa_coverage="family")

    def test_hsa_limit_counts_months_of_coverage_and_amounts_outside_payroll(self):
        # Self-only 2026: 4,400 x 6/12 = 2,200.00 for six months of coverage.
        with self.assertRaisesRegex(PayrollV1Error, r"2,?200\.00.*6 month\(s\).*last-month rule"):
            result(hsa=D("100"), hsa_coverage="self", hsa_months=6, prior_hsa=D("2150"))
        self.assertEqual(result(hsa=D("50"), hsa_coverage="self", hsa_months=6, prior_hsa=D("2150")).hsa, D("50.00"))
        # Family 8,750 with 1,500 put in outside payroll and 7,200 through it: 50 left, so 60 is refused.
        with self.assertRaisesRegex(PayrollV1Error, r"8,?760\.00.*8,?750\.00.*50\.00 is left"):
            result(hsa=D("60"), hsa_coverage="family", prior_hsa=D("7200"), hsa_outside=D("1500"))
        with self.assertRaisesRegex(PayrollV1Error, "1 to 12"):
            result(hsa=D("10"), hsa_coverage="self", hsa_months=0)

    def test_coverage_is_needed_only_with_hsa_amounts(self):
        self.assertEqual(result(hsa_coverage="").hsa, D("0.00"))
        with self.assertRaisesRegex(PayrollV1Error, "self-only or family"):
            result(hsa=D("10"), hsa_coverage="")
        with self.assertRaisesRegex(PayrollV1Error, "limits for 2027 are not entered"):
            employee_result(person(hsa=D("10")), 2027, StateRules(), date(2027, 6, 4))
