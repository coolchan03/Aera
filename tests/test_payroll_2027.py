"""2027 pay: figures from Publication 15 and 15-T (2027) and the state documents named in state_withholding."""
import unittest
from datetime import date
from decimal import Decimal as D

from aera import state_programs, state_withholding, tax_rules

PAID = date(2027, 1, 15)


def tax(state, wages, periods, answers, status="single"):
    return state_withholding.withholding(state, D(wages), periods, answers, status, PAID)


class FederalTests(unittest.TestCase):
    def test_brackets_and_wage_base(self):
        self.assertEqual(tax_rules.annual_percentage_tax(D("60025"), "single", year=2027), D("5987.00"))
        self.assertEqual(tax_rules.annual_percentage_tax(D("45900"), "married", year=2027), D("2560.00"))
        self.assertEqual(tax_rules.get_year(2027).ss_wage_base, D("192300"))
        self.assertEqual(tax_rules.annual_percentage_tax(D("57900"), "single"), D("5800.00"))  # 2026 unchanged


class StateTests(unittest.TestCase):
    def test_published_examples(self):
        self.assertEqual(tax("SC", "1000", 52, {"allowances": 3}), D("29.81"))  # WH-1603F example
        self.assertEqual(tax("CA", "2400", 24, {"allowances": 4}, "mfj"), D("2.52"))  # Method B example E
        self.assertEqual(tax("CA", "4750", 12, {"allowances": 4}, "mfj"), D("3.93"))  # example F

    def test_flat_and_bracket_states(self):
        self.assertEqual(tax("IL", "1000", 52, {"line1": 1}), D("46.62"))  # (1000 - 3025/52) x 4.95%
        self.assertEqual(tax("AZ", "1000", 26, {}), D("20.00"))
        self.assertEqual(tax("CO", "1000", 52, {}), D("35.15"))  # 46500 taxable: 925 + 4.2% of 21500, / 52
        self.assertEqual(tax("NY", "1000", 52, {}), D("42.29"))  # 572 + 5.3% of (44600 - 13900), / 52

    def test_a_state_without_a_2027_document_is_refused(self):
        with self.assertRaisesRegex(state_withholding.StateWithholdingError, "2027"):
            tax("GA", "1000", 52, {})
        self.assertGreater(tax("GA", "1000", 52, {"use_2026_rules": 1}), D("0"))  # the user's explicit choice

    def test_vermont_2027_percentage_method(self):
        # Weekly 1,500, one allowance: 78,000 - 5,600 = 72,400 a year; 1,755.40 + 6.6% x 15,950 = 2,808.10; / 52.
        self.assertEqual(tax("VT", "1500.00", 52, {"allowances": 1}), D("54.00"))
        # Married: 72,400 - 12,188 = 60,212 x 3.35% = 2,017.10; / 52 = 38.79.
        self.assertEqual(tax("VT", "1500.00", 52, {"allowances": 1}, "mfj"), D("38.79"))
        self.assertEqual(tax("VT", "70.00", 52, {"allowances": 0}), D("0.00"))

    def test_states_that_published_late_in_december(self):
        self.assertEqual(tax("KY", "3270", 12, {}), D("104.33"))  # the 42A003 (TCF) example
        # Mississippi: 52000 - 2300 - 6000 - 10000 = 33700 at 3.75%, / 52, whole dollars (4% gave 26)
        self.assertEqual(tax("MS", "1000", 52, {"exemption_amount": "6000"}), D("24"))
        self.assertEqual(tax("MS", "5000", 12, {"exemption_amount": "12000"}, "mfj"), D("104"))
        self.assertEqual(tax("MI", "1000", 26, {"exemptions": 2}), D("22.56"))  # 6,100 each

    def test_published_examples_read_on_new_years_day(self):
        self.assertEqual(tax("VA", "2649", 24, {"exemptions": 5}), D("108.42"))
        self.assertEqual(tax("OK", "1825", 24, {"allowances": 2}, "mfj"), D("37"))
        # Montana prints nine examples. The ninth says $33 for 1,375 semimonthly, but 4.7% of (1,375 - 692) is 32.10:
        # $33 was the 2026 answer to the same example. Aera follows the formula.
        self.assertEqual(tax("MT", "1375", 24, {}), D("32"))
        for wages, periods, status, due in (("3642", 26, "single", 145), ("475", 52, "single", 7), ("1416", 24, "mfj", 2),
                                            ("7335", 26, "mfj", 292), ("725", 52, "mfj", 4),
                                            ("1375", 24, "hoh", 16), ("4950", 26, "hoh", 190), ("575", 52, "hoh", 5)):
            self.assertEqual(tax("MT", wages, periods, {}, status), D(due), (wages, status))
        self.assertEqual(tax("ID", "26100", 1, {}), D("530.00"))

    def test_montana_amounts_at_the_second_step_follow_from_the_first(self):
        from aera.state_withholding_tables import _MT_2027
        for periods, columns in _MT_2027.items():
            for start, upper, amount in columns:
                self.assertAlmostEqual((upper - start) * D(".047"), D(amount), delta=D("1"), msg=periods)

    def test_texas_and_mississippi_wage_bases_are_set_by_law(self):
        from aera.state_unemployment import BASES_2027
        self.assertEqual((BASES_2027.get("TX"), BASES_2027.get("MS")), (D("9000"), D("14000")))

    def test_states_whose_2026_publication_still_applies(self):
        for state in ("NJ", "OH", "WV"):
            self.assertGreater(tax(state, "1000", 52, {}), D("0"), state)

    def test_states_with_2027_documents(self):
        self.assertEqual(tax("IA", "2100", 26, {"allowance_amount": "40"}), D("58.68"))  # Iowa formula example 1
        self.assertEqual(state_withholding.withholding("MO", D("35000") / 12, 12, {"status": "spouse_works"},
                                                       "mfj", PAID), D("57.00"))  # Missouri's example
        self.assertEqual(state_withholding.withholding("OR", D("25000") / 52, 52, {}, "single", PAID,
                                                       D("1000") / 52), D("34.00"))  # base 21000, $1,780 a year
        self.assertEqual(tax("NE", "1000", 52, {}), D("32.76"))
        self.assertEqual(tax("RI", "1000", 52, {}), D("37.50"))
        self.assertEqual(tax("MA", "1000", 52, {"exemptions": 1, "fica_now": "76.50", "fica_used": "0"}),
                         D("41.93"))
        for state in ("CT", "DE", "KS", "PA", "UT", "WI"):
            self.assertGreater(tax(state, "1000", 52, {"personal": 0} if state == "KS" else {}), D("0"))

    def test_programs(self):
        rows = dict((c, a) for c, a, _e in state_programs.contributions("CA", D("1000"), D("0"), year=2027))
        self.assertEqual(rows["CA-SDI"], D("14.00"))
        rows = state_programs.contributions("NY", D("1000"), D("99000"), periods=52, year=2027)
        self.assertEqual(dict((c, a) for c, a, _e in rows)["NY-PFL"], D("4.33"))  # up to the 451.81 cap
        rows = state_programs.contributions("WA", D("1000"), D("0"), year=2027, size=60)
        self.assertEqual(rows[0], ("WA-PFML", D("8.48"), D("3.52")))  # 1.2%, 70.7% from the worker
        rows = dict((c, a) for c, a, _e in state_programs.contributions("RI", D("1000"), D("0"), year=2027))
        self.assertEqual(rows["RI-TDI"], D("12.00"))


class PayRunTests(unittest.TestCase):
    def run_one(self, state, **extra):
        from aera import payroll_v1 as p
        employee = p.EmployeeInput(employee_id="E1", name="Synthetic", state=state, salary=D("1000"),
                                   hourly_rate=None, regular_hours=D("0"), overtime_hours=D("0"),
                                   pay_periods=52, overtime_threshold=D("40"), overtime_multiplier=D("1.5"),
                                   filing_status="single", w4=p.W4Inputs(False, D("0"), D("0"), D("0"), D("0")),
                                   prior_ss=D("0"), prior_medicare=D("0"), prior_futa=D("0"), prior_suta=D("0"),
                                   **extra)
        return p.employee_result(employee, 2027, p.StateRules(), PAID)

    def test_a_state_without_a_confirmed_wage_base_needs_the_notice(self):
        from aera import payroll_v1 as p
        self.assertEqual(self.run_one("UT").suta_employer, D("0.00"))
        for state in ("UT", "RI"):
            with self.assertRaisesRegex(p.PayrollV1Error, "wage base"):
                self.run_one(state, suta_rate=D("2.7"))
        self.assertEqual(self.run_one("UT", suta_rate=D("2.7"), suta_wage_base=D("9000")).suta_employer, D("27.00"))

    def test_confirmed_wage_bases_are_used_without_asking(self):
        texas = self.run_one("TX", suta_rate=D("2.7"))
        self.assertEqual((texas.suta_wage_base, texas.suta_employer), (D("9000"), D("27.00")))
        for state, base in (("WY", "34900"), ("MO", "8500"), ("DE", "16500"), ("NY", "18600"), ("OK", "24400")):
            self.assertEqual(self.run_one(state, suta_rate=D("2")).suta_wage_base, D(base), state)

    def test_every_2027_wage_base_names_its_source(self):
        from aera.state_unemployment import BASES_2027, SOURCES_2027
        self.assertEqual(set(BASES_2027), set(SOURCES_2027))
        self.assertTrue(all(SOURCES_2027.values()))



if __name__ == "__main__":
    unittest.main()


class LaterStateTests(unittest.TestCase):
    def test_indiana_nc_and_minnesota(self):
        answers = {"exemptions": 5, "dependents": 3, "first_time_dependents": 1, "adopted": 2, "local_rate": "1"}
        self.assertEqual(tax("IN", "800", 52, answers), D("18.45"))  # Departmental Notice #1 example
        self.assertEqual(tax("NC", "450", 52, {"allowances": 2}), D("4.00"))  # NC-30 annualized method
        self.assertEqual(tax("MN", "1000", 52, {"allowances": 0}), D("52.13"))
