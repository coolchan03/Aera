"""2026 federal forms worked out from saved pay runs and vendor payments."""
import io
import unittest
from datetime import date
from decimal import Decimal as D

from aera import tax_forms as tf
from aera.payroll_v1 import EmployeeInput, StateRules, W4Inputs, approve_run, run_payroll

Z = D("0")
EMPLOYER = {"ein": "12-3456789", "name": "Synthetic Co", "address": "1 Example Street", "city": "Austin",
            "state": "TX", "zip": "73301"}
EMPLOYEE = {"ssn": "000-00-0000", "first": "Test", "last": "Employee", "address": "2 Example Street",
            "city": "Austin", "state": "TX", "zip": "73301"}


def run(number, day, salary="2000.00", state="TX", pretax=(), prior="0", approve=True, employee="E-1"):
    person = EmployeeInput(employee, "Test Employee", state, "single", 26, None, Z, None, D(salary), D("40"),
                           D("1.5"), W4Inputs(False, Z, Z, Z, Z), pretax=pretax,
                           prior_ss=D(prior), prior_medicare=D(prior), prior_futa=D(prior))
    made = run_payroll(f"R{number}", date.fromisoformat(day), [person], "preparer", 2026, StateRules())
    return approve_run(made, "approver") if approve else made


RUNS = [run(1, "2026-01-09"), run(2, "2026-03-13", pretax=(("health", D("100.00")),)), run(3, "2026-04-10"),
        run(4, "2026-04-24", approve=False)]


class Form941Tests(unittest.TestCase):
    def test_first_quarter_lines(self):
        form = tf.form_941(RUNS, 1)
        r1, r2 = RUNS[0].results[0], RUNS[1].results[0]
        self.assertEqual(form["1"], 1)
        self.assertEqual(form["2"], D("3900.00"))
        self.assertEqual(form["3"], r1.income_tax + r2.income_tax)
        self.assertEqual((form["5a"], form["5a_tax"]), (D("3900.00"), D("483.60")))
        self.assertEqual((form["5c"], form["5c_tax"]), (D("3900.00"), D("113.10")))
        self.assertEqual(form["5e"], D("596.70"))
        withheld = sum(r.ss_employee + r.ss_employer + r.medicare_employee + r.medicare_employer
                       for r in (r1, r2))
        self.assertEqual(form["7"], withheld - form["5e"])
        self.assertEqual(form["12"], form["3"] + form["5e"] + form["7"])
        self.assertEqual(form["14"], form["12"])

    def test_drafts_are_ignored_and_deposits_reduce_the_balance(self):
        form = tf.form_941(RUNS, 2, deposits=D("10000"))
        self.assertEqual(form["2"], D("2000.00"))
        self.assertEqual((form["14"], form["15a"]), (Z, D("10000") - form["12"]))

    def test_no_runs_is_refused(self):
        with self.assertRaises(tf.TaxFormError):
            tf.form_941(RUNS, 4)


class AnnualTests(unittest.TestCase):
    def test_940_caps_futa_wages_at_7000_for_each_employee(self):
        runs = [run(n, f"2026-0{n}-15", salary="3000.00", prior=str(3000 * (n - 1))) for n in (1, 2, 3)]
        form = tf.form_940(runs)
        self.assertEqual((form["3"], form["5"], form["7"], form["8"]), (D("9000"), D("2000"), D("7000"), D("42.00")))
        self.assertEqual(form["12"], D("42.00"))

    def test_940_applies_the_california_credit_reduction(self):
        form = tf.form_940([run(1, "2026-01-15", state="TX")], credit_reduction_wages={"CA": D("1000")})
        self.assertEqual(form["11"], D("15.00"))

    def test_social_security_wages_stop_at_the_wage_base(self):
        runs = [run(1, "2026-01-15", salary="180000.00"), run(2, "2026-02-15", salary="10000.00", prior="180000")]
        form = tf.form_w2(runs, "E-1")
        self.assertEqual((form["1"], form["3"], form["5"]), (D("190000"), D("184500"), D("190000")))

    def test_history_that_disagrees_with_the_withholding_is_refused(self):
        with self.assertRaises(tf.TaxFormError):
            tf.form_w2([run(1, "2026-01-15", prior="184500")], "E-1")

    def test_w3_adds_up_the_w2s_and_944_matches_the_year(self):
        runs = RUNS[:3] + [run(9, "2026-05-08", employee="E-2")]
        total = tf.form_w3(runs)
        self.assertEqual(total["count"], 2)
        self.assertEqual(total["1"], tf.form_w2(runs, "E-1")["1"] + tf.form_w2(runs, "E-2")["1"])
        self.assertEqual(tf.form_944(runs)["1"], total["1"])


class InformationReturnTests(unittest.TestCase):
    PAYMENTS = [("V1", "2026-02-01", D("1500")), ("V1", "2026-09-01", D("600")),
                ("V2", "2026-03-01", D("1999.99")), ("V1", "2025-12-31", D("9000"))]

    def test_only_flagged_vendors_at_2000_or_more_in_the_year(self):
        self.assertEqual(tf.nec_totals(self.PAYMENTS, {"V1", "V2"}), {"V1": D("2100")})
        self.assertEqual(tf.nec_totals(self.PAYMENTS, set()), {})


class PdfTests(unittest.TestCase):
    def values(self, data):
        from pypdf import PdfReader
        fields = PdfReader(io.BytesIO(data)).get_fields()
        return " | ".join(str(f.get("/V", "")) for f in fields.values() if f.get("/V"))

    def test_every_form_is_filled_into_the_official_pdf(self):
        payer = {"name": "Vendor (test)", "tin": "00-0000000", "address": "3 Example", "city": "Austin",
                 "state": "TX", "zip": "73301"}
        made = {
            "941": tf.pdf_941(tf.form_941(RUNS, 1), EMPLOYER, 1),
            "940": tf.pdf_940(tf.form_940(RUNS), EMPLOYER),
            "944": tf.pdf_944(tf.form_944(RUNS), EMPLOYER),
            "w2": tf.pdf_w2(tf.form_w2(RUNS, "E-1"), EMPLOYER, EMPLOYEE),
            "w3": tf.pdf_w3(tf.form_w3(RUNS), EMPLOYER),
            "nec": tf.pdf_1099nec(D("2100"), EMPLOYER, payer),
            "1096": tf.pdf_1096({"count": 1, "total": D("2100")}, EMPLOYER),
        }
        for name, data in made.items():
            self.assertTrue(data.startswith(b"%PDF"), name)
            self.assertIn("Synthetic Co", self.values(data), name)
        self.assertIn("3900", self.values(made["941"]))
        self.assertIn("000-00-0000", self.values(made["w2"]))
        self.assertIn("2100.00", self.values(made["nec"]))

    def test_employer_details_are_required(self):
        with self.assertRaises(tf.TaxFormError):
            tf.pdf_941(tf.form_941(RUNS, 1), {"name": "No EIN"}, 1)


class BlankAndCorrectedFormTests(unittest.TestCase):
    def values(self, data):
        from pypdf import PdfReader
        fields = PdfReader(io.BytesIO(data)).get_fields()
        return [str(f.get("/V", "")) for f in fields.values() if f.get("/V")]

    def test_w4_and_w9_are_prefilled_with_names_and_addresses_only(self):
        w4 = self.values(tf.pdf_w4(EMPLOYER, EMPLOYEE))
        self.assertIn("Test", w4)
        self.assertIn("12-3456789", w4)
        w9 = self.values(tf.pdf_w9({"name": "Vendor (test)", "address": "3 Example"}, EMPLOYER))
        self.assertIn("Vendor (test)", w9)
        self.assertTrue(any("Synthetic Co" in v for v in w9))

    def test_w2c_fills_only_the_boxes_that_changed(self):
        form = tf.form_w2(RUNS, "E-1")
        previous = {"1": "100.00", "2": str(form["2"])}
        values = self.values(tf.pdf_w2c(form, EMPLOYER, EMPLOYEE, previous))
        self.assertIn("100.00", values)
        self.assertIn(f"{form['1']:.2f}", values)
        self.assertNotIn(f"{form['2']:.2f}", values)

    def test_w2c_needs_a_difference(self):
        form = tf.form_w2(RUNS, "E-1")
        for previous in ({}, {"1": str(form["1"])}, {"1": "abc"}):
            with self.assertRaises(tf.TaxFormError):
                tf.pdf_w2c(form, EMPLOYER, EMPLOYEE, previous)

    def test_a_corrected_1099_is_marked(self):
        payee = {"name": "V", "tin": "11-1111111", "address": "a", "city": "c", "state": "TX", "zip": "73301"}
        self.assertIn("/2", self.values(tf.pdf_1099nec(D("2100"), EMPLOYER, payee, corrected=True)))
        self.assertNotIn("/2", self.values(tf.pdf_1099nec(D("2100"), EMPLOYER, payee)))
