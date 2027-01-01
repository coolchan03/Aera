"""Texas and Mississippi quarterly unemployment return worksheets from approved pay runs. Synthetic data only."""
import unittest
from datetime import date
from decimal import Decimal as D
from io import BytesIO

from aera import state_returns as sr
from aera.payroll_v1 import EmployeeResult, PayRun

try:
    from pypdf import PdfReader
except ImportError:  # pragma: no cover - reportlab and pypdf are in requirements-ui
    PdfReader = None


def employee(employee_id, name, state="TX", wages="4000", suta="0", figured=True):
    wages = D(wages)
    return EmployeeResult(
        employee_id=employee_id, name=name, state=state, gross=wages, pretax=D("0"), posttax=D("0"),
        fica_wages=wages, income_tax=D("0"), state_income_tax=D("0"), ss_employee=D("0"),
        medicare_employee=D("0"), additional_medicare=D("0"), ss_employer=D("0"), medicare_employer=D("0"),
        futa_employer=D("0"), net_pay=wages, suta_employer=D(suta), suta_figured=figured)


def pay_run(run_id, day, results, status="approved"):
    return PayRun(run_id, date.fromisoformat(day), int(day[:4]), "Preparer", status,
                  "Approver" if status == "approved" else "", tuple(results))


def lines(result):
    return dict(sr.worksheet_lines(result))


class TexasReturnTests(unittest.TestCase):
    def test_q1_taxable_wages_and_tax_due(self):
        runs = [pay_run("R1", "2026-02-15",
                        [employee("T1", "Alpha", wages="4000", suta="108.00"),
                         employee("T2", "Beta", wages="10000", suta="243.00")])]
        result = sr.build_return(runs, "TX", 2026, 1, "2.7")
        self.assertEqual(result.total_wages, D("14000"))
        self.assertEqual(result.total_excess_wages, D("1000"))
        self.assertEqual(result.total_taxable_wages, D("13000"))
        self.assertEqual(result.ui_contribution, D("351.00"))
        self.assertEqual(result.total_due, D("351.00"))
        self.assertIsNone(result.training_contribution)
        self.assertEqual(result.payroll_suta, D("351.00"))
        self.assertEqual(result.payroll_difference, D("0.00"))
        self.assertTrue(result.reconciled)
        self.assertEqual(result.due_date, date(2026, 4, 30))
        self.assertEqual(result.form_short, "TWC-C-3")
        rows = lines(result)
        self.assertEqual(rows["Item 4 - Tax rate (employer-supplied)"], "2.70%")
        self.assertEqual(rows["Item 7 - Quarterly report period"], "12026")
        self.assertEqual(rows["Item 13 - Total (gross) wages paid this quarter"], "$14,000.00")
        self.assertEqual(rows["Wages over the $9,000 annual base (not taxable)"], "$1,000.00")
        self.assertEqual(rows["Item 14 - Taxable wages paid this quarter"], "$13,000.00")
        self.assertEqual(rows["Item 15 - Tax due (Item 14 x Item 4)"], "$351.00")
        self.assertEqual(rows["Reconciled with payroll SUTA"], "Yes")
        self.assertEqual(len(result.employees), 2)
        alpha = next(e for e in result.employees if e.employee_id == "T1")
        self.assertEqual((alpha.wages, alpha.prior_wages, alpha.taxable_wages, alpha.excess_wages),
                         (D("4000"), D("0"), D("4000"), D("0")))

    def test_second_quarter_uses_earlier_approved_runs_and_ignores_other_runs(self):
        runs = [
            pay_run("Q1", "2026-02-15", [employee("T1", "Alpha", wages="8000", suta="0")]),
            pay_run("Q2", "2026-05-15", [employee("T1", "Alpha", wages="3000", suta="27.00"),
                                         employee("T2", "Beta", wages="5000", suta="135.00")]),
            pay_run("DRAFT", "2026-05-20", [employee("T1", "Alpha", wages="5000")], status="draft"),
            pay_run("MS", "2026-05-15", [employee("M1", "Gamma", state="MS", wages="7000", suta="70.00")]),
            pay_run("LATER", "2026-08-15", [employee("T1", "Alpha", wages="9999")]),
        ]
        result = sr.build_return(runs, "TX", 2026, 2, "2.7")
        self.assertEqual(result.total_wages, D("8000"))
        self.assertEqual(result.total_excess_wages, D("2000"))
        self.assertEqual(result.total_taxable_wages, D("6000"))
        self.assertEqual(result.ui_contribution, D("162.00"))
        self.assertTrue(result.reconciled)
        self.assertNotIn("M1", [e.employee_id for e in result.employees])
        alpha = next(e for e in result.employees if e.employee_id == "T1")
        self.assertEqual((alpha.wages, alpha.prior_wages, alpha.taxable_wages, alpha.excess_wages),
                         (D("3000"), D("8000"), D("1000"), D("2000")))
        self.assertEqual(lines(result)["Item 7 - Quarterly report period"], "22026")
        self.assertEqual(result.due_date, date(2026, 7, 31))

    def test_payroll_mismatch_and_unpriced_runs_are_reported(self):
        runs = [pay_run("R1", "2026-02-15",
                        [employee("T1", "Alpha", wages="5000", suta="100.00"),
                         employee("T2", "Beta", wages="2000", suta="0", figured=False)])]
        result = sr.build_return(runs, "TX", 2026, 1, "2.7")
        self.assertEqual(result.total_taxable_wages, D("7000"))
        self.assertEqual(result.ui_contribution, D("189.00"))
        self.assertEqual(result.payroll_suta, D("100.00"))
        self.assertEqual(result.payroll_difference, D("89.00"))
        self.assertEqual(result.unpriced_results, 1)
        self.assertFalse(result.reconciled)
        self.assertEqual(lines(result)["Reconciled with payroll SUTA"], "No")
        self.assertEqual(lines(result)["Difference (Item 15 minus payroll SUTA)"], "$89.00")
        text = " ".join(result.warnings)
        self.assertIn("differs from payroll SUTA", text)
        self.assertIn("no SUTA rate", text)

    def test_workweek_due_dates_move_weekends_to_monday(self):
        q3 = sr.build_return([pay_run("A", "2026-08-15", [employee("T1", "Alpha", suta="0")])], "TX", 2026, 3, "0")
        q4 = sr.build_return([pay_run("B", "2026-11-15", [employee("T1", "Alpha", suta="0")])], "TX", 2026, 4, "0")
        self.assertEqual(q3.due_date, date(2026, 11, 2))   # Oct 31, 2026 is a Saturday
        self.assertEqual(q4.due_date, date(2027, 2, 1))    # Jan 31, 2027 is a Sunday
        self.assertIn("Check before filing", lines(q3))
        self.assertTrue(any("0.00%" in value for value in lines(q3).values()))

    def test_worksheet_pdf_has_form_items_and_employee_detail(self):
        runs = [pay_run("R1", "2026-02-15", [employee("T1", "Alpha", wages="4000", suta="108.00")])]
        result = sr.build_return(runs, "TX", 2026, 1, "2.7")
        try:
            data = sr.pdf_bytes(result, "Synthetic Returns LLC")
        except sr.StateReturnError as error:
            self.skipTest(str(error))
        self.assertTrue(data.startswith(b"%PDF"))
        if PdfReader is not None:
            text = "\n".join(page.extract_text() or "" for page in PdfReader(BytesIO(data)).pages)
            self.assertIn("Form C-3", text)
            self.assertIn("Synthetic Returns LLC", text)
            self.assertIn("Item 15", text)
            self.assertIn("Alpha", text)
            self.assertIn("Social Security numbers are not stored", text)
            self.assertIn("twc.texas.gov", text)

    def test_training_rate_is_refused_for_texas(self):
        runs = [pay_run("R1", "2026-02-15", [employee("T1", "Alpha")])]
        with self.assertRaises(sr.StateReturnError) as ctx:
            sr.build_return(runs, "TX", 2026, 1, "2.7", "0.20")
        self.assertIn("Texas", str(ctx.exception))


class MississippiReturnTests(unittest.TestCase):
    def test_ui2_items_and_training_contribution(self):
        runs = [pay_run("R1", "2026-02-15",
                        [employee("M1", "Gamma", state="MS", wages="16000", suta="140.00"),
                         employee("M2", "Delta", state="MS", wages="6000", suta="60.00")])]
        result = sr.build_return(runs, "MS", 2026, 1, "1.0", "0.20")
        self.assertEqual(result.total_wages, D("22000"))
        self.assertEqual(result.total_excess_wages, D("2000"))
        self.assertEqual(result.total_taxable_wages, D("20000"))
        self.assertEqual(result.ui_contribution, D("200.00"))
        self.assertEqual(result.training_contribution, D("40.00"))
        self.assertEqual(result.total_due, D("240.00"))
        self.assertEqual(result.payroll_suta, D("200.00"))
        self.assertTrue(result.reconciled)
        rows = lines(result)
        self.assertEqual(rows["Item 5 - Total gross wages paid this quarter"], "$22,000.00")
        self.assertEqual(rows["Item 6 - Non-taxable wages paid this quarter (over the $14,000 annual base)"],
                         "$2,000.00")
        self.assertEqual(rows["Item 7 - Taxable wages paid this quarter (Item 5 minus Item 6)"], "$20,000.00")
        self.assertEqual(rows["Item 8 - UI contributions due (Item 7 x UI rate)"], "$200.00")
        self.assertEqual(rows["Item 9 - Training contributions due (Item 7 x training rate)"], "$40.00")
        self.assertEqual(rows["Item 10 - Total contributions due (Items 8 plus 9)"], "$240.00")
        self.assertEqual(rows["Reconciled with payroll UI contributions"], "Yes")
        self.assertEqual(result.form_short, "MDES-UI-2-UI-3")
        self.assertEqual(result.due_date, date(2026, 4, 30))
        gamma = next(e for e in result.employees if e.employee_id == "M1")
        self.assertEqual(gamma.wages, D("16000"))
        self.assertEqual(gamma.taxable_wages, D("14000"))
        self.assertEqual(gamma.excess_wages, D("2000"))

    def test_second_quarter_applies_the_14000_base_using_earlier_quarters(self):
        runs = [
            pay_run("Q1", "2026-02-15", [employee("M1", "Gamma", state="MS", wages="10000", suta="100.00")]),
            pay_run("Q2", "2026-05-15", [employee("M1", "Gamma", state="MS", wages="6000", suta="44.00"),
                                         employee("M2", "Delta", state="MS", wages="3000", suta="33.00")]),
            pay_run("TX", "2026-05-15", [employee("T1", "Other", state="TX", wages="9000", suta="0")]),
        ]
        result = sr.build_return(runs, "MS", 2026, 2, "1.10", "0.20")
        self.assertEqual(result.total_wages, D("9000"))
        self.assertEqual(result.total_excess_wages, D("2000"))
        self.assertEqual(result.total_taxable_wages, D("7000"))
        self.assertEqual(result.ui_contribution, D("77.00"))
        self.assertEqual(result.training_contribution, D("14.00"))
        self.assertEqual(result.total_due, D("91.00"))
        self.assertEqual(result.payroll_suta, D("77.00"))
        self.assertTrue(result.reconciled)
        gamma = next(e for e in result.employees if e.employee_id == "M1")
        self.assertEqual((gamma.wages, gamma.prior_wages, gamma.taxable_wages, gamma.excess_wages),
                         (D("6000"), D("10000"), D("4000"), D("2000")))
        self.assertEqual(result.due_date, date(2026, 7, 31))

    def test_missing_or_bad_training_rate_is_refused(self):
        runs = [pay_run("R1", "2026-02-15", [employee("M1", "Gamma", state="MS", suta="40.00")])]
        for value in (None, "", "  ", "abc", "-1", "21"):
            with self.subTest(value=value):
                with self.assertRaises(sr.StateReturnError) as ctx:
                    sr.build_return(runs, "MS", 2026, 1, "1.0", value)
                self.assertIn("training contribution rate", str(ctx.exception))

    def test_payroll_mismatch_is_reported(self):
        runs = [pay_run("R1", "2026-02-15", [employee("M1", "Gamma", state="MS", suta="50.00")])]
        result = sr.build_return(runs, "MS", 2026, 1, "1.5", "0.20")
        self.assertEqual(result.ui_contribution, D("60.00"))
        self.assertEqual(result.training_contribution, D("8.00"))
        self.assertEqual(result.total_due, D("68.00"))
        self.assertEqual(result.payroll_difference, D("10.00"))
        self.assertFalse(result.reconciled)
        self.assertEqual(lines(result)["Reconciled with payroll UI contributions"], "No")

    def test_pdf_names_ui2_and_employee_detail(self):
        runs = [pay_run("R1", "2026-02-15", [employee("M1", "Gamma", state="MS", wages="4000", suta="40.00")])]
        result = sr.build_return(runs, "MS", 2026, 1, "1.0", "0.20")
        try:
            data = sr.pdf_bytes(result, "Synthetic Mississippi Co")
        except sr.StateReturnError as error:
            self.skipTest(str(error))
        self.assertTrue(data.startswith(b"%PDF"))
        if PdfReader is not None:
            text = "\n".join(page.extract_text() or "" for page in PdfReader(BytesIO(data)).pages)
            self.assertIn("Form UI-2", text)
            self.assertIn("Synthetic Mississippi Co", text)
            self.assertIn("Gamma", text)
            self.assertIn("Social Security numbers are not stored", text)
            self.assertIn("mdes.ms.gov", text)


class NextYearTests(unittest.TestCase):
    def test_2027_returns_use_the_2027_wage_bases(self):
        for state, base, extra in (("TX", "9000", {}), ("MS", "14000", {"training_rate_percent": "0"}),
                                   ("DE", "16500", {})):
            with self.subTest(state=state):
                runs = [pay_run("OLD", "2026-12-15", [employee("E1", "Alpha", state=state, wages="9000")]),
                        pay_run("NEW", "2027-02-15", [employee("E1", "Alpha", state=state, wages="20000")])]
                result = sr.build_return(runs, state, 2027, 1, "1", **extra)
                self.assertEqual((result.wage_base, result.total_wages, result.total_taxable_wages),
                                 (D(base), D("20000"), D(base)))  # the 2026 wages do not count toward 2027
                self.assertEqual(result.due_date, date(2027, 4, 30))


class RefusalTests(unittest.TestCase):
    def setUp(self):
        self.runs = [pay_run("R1", "2026-02-15", [employee("T1", "Alpha", wages="4000", suta="108.00"),
                                                  employee("M1", "Gamma", state="MS", wages="4000", suta="40.00")])]

    def test_bad_state_year_and_quarter_are_refused(self):
        cases = (("CA", 2026, 1, "2.7"), ("ZZ", 2026, 1, "2.7"), ("TX", 2025, 1, "2.7"), ("TX", 2028, 1, "2.7"),
                 ("TX", 2026, 0, "2.7"), ("TX", 2026, 5, "2.7"), ("TX", True, 1, "2.7"), ("TX", 2026, True, "2.7"),
                 ("TX", "2026", 1, "2.7"))
        for state, year, quarter, rate in cases:
            with self.subTest(state=state, year=year, quarter=quarter):
                with self.assertRaises(sr.StateReturnError):
                    sr.build_return(self.runs, state, year, quarter, rate)

    def test_bad_rates_are_refused(self):
        for value in (None, "", "  ", "abc", "-0.1", "20.01", "NaN", True):
            with self.subTest(value=value):
                with self.assertRaises(sr.StateReturnError):
                    sr.build_return(self.runs, "TX", 2026, 1, value)

    def test_no_approved_runs_for_that_state_and_quarter_is_refused(self):
        with self.assertRaises(sr.StateReturnError) as ctx:
            sr.build_return([], "TX", 2026, 1, "2.7")
        self.assertIn("No approved Texas pay runs", str(ctx.exception))
        with self.assertRaises(sr.StateReturnError) as ctx:
            sr.build_return(self.runs, "TX", 2026, 3, "2.7")
        self.assertIn("No approved Texas pay runs", str(ctx.exception))
        only_ms = [pay_run("M", "2026-02-15", [employee("M1", "Gamma", state="MS", suta="40.00")])]
        with self.assertRaises(sr.StateReturnError):
            sr.build_return(only_ms, "TX", 2026, 1, "2.7")
        draft = [pay_run("D", "2026-02-15", [employee("T1", "Alpha")], status="draft")]
        with self.assertRaises(sr.StateReturnError):
            sr.build_return(draft, "TX", 2026, 1, "2.7")

    def test_zero_rate_is_allowed_but_warned(self):
        runs = [pay_run("R1", "2026-02-15", [employee("T1", "Alpha", wages="4000", suta="0")])]
        result = sr.build_return(runs, "TX", 2026, 1, "0")
        self.assertEqual(result.ui_contribution, D("0.00"))
        self.assertTrue(any("0.00%" in warning for warning in result.warnings))


if __name__ == "__main__":
    unittest.main()
