"""Alabama, Colorado and Missouri 2026, against the states' published formulas and examples."""
import unittest
from decimal import Decimal as D

from aera.state_withholding import StateWithholdingError, withholding


class MoreStateTests(unittest.TestCase):
    def test_alabama_published_example(self):
        # Booklet page 6: "M", 2 dependents, $850 weekly, federal $35.19 a week -> $29.59
        answers = {"exemption": "M", "dependents": 2}
        self.assertEqual(withholding("AL", D("850"), 52, answers, federal=D("35.19")), D("29.59"))
        with self.assertRaises(StateWithholdingError):
            withholding("AL", D("850"), 52, None, federal=D("35.19"))
        with self.assertRaises(StateWithholdingError):
            withholding("AL", D("850"), 52, answers)

    def test_colorado_worksheet(self):
        # (1000*26 - 5500) * 4.4% / 26
        self.assertEqual(withholding("CO", D("1000"), 26, None), D("34.69"))
        self.assertEqual(withholding("CO", D("1000"), 26, None, "mfj"), D("25.38"))
        self.assertEqual(withholding("CO", D("1000"), 26, {"allowance": "0"}), D("44.00"))

    def test_missouri_formula_rounds_to_whole_dollars(self):
        # 35,000 a year less 16,100 = 18,900: brackets 0+26.96+33.70+40.44+47.18+53.92+60.66+4.7%*9,464
        self.assertEqual(withholding("MO", D("35000"), 1, None), D("708"))
        with self.assertRaises(StateWithholdingError):
            withholding("MO", D("1000"), 26, None, "mfj")
        self.assertGreater(withholding("MO", D("2000"), 26, {"status": "spouse_works"}, "mfj"),
                           withholding("MO", D("2000"), 26, {"status": "spouse_not_working"}, "mfj"))


class SecondBatchTests(unittest.TestCase):
    def test_wisconsin_published_examples(self):
        self.assertEqual(withholding("WI", D("350"), 52, {"exemptions": 1}), D("7.59"))
        self.assertEqual(withholding("WI", D("500"), 52, {"exemptions": 3}), D("14.34"))

    def test_oklahoma_published_example(self):
        self.assertEqual(withholding("OK", D("1825"), 24, {"allowances": 2}, "mfj"), D("37"))

    def test_kansas_published_example(self):
        answers = {"personal": 2, "dependents": 1}
        self.assertEqual(withholding("KS", D("2000"), 24, answers, "mfj"), D("41"))

    def test_virginia_published_example(self):
        self.assertEqual(withholding("VA", D("2649"), 24, {"exemptions": 5}), D("109.50"))

    def test_nebraska_table_and_minimum(self):
        # single, no allowances: (1000*26 - 21810) * 4.21% + 560.35, over 26
        self.assertEqual(withholding("NE", D("1000"), 26, None), D("28.34"))
        # many allowances: under 1.5% of wages, so at least half of a single person's with one
        half = withholding("NE", D("1000"), 26, {"allowances": 1}) / 2
        self.assertAlmostEqual(withholding("NE", D("1000"), 26, {"allowances": 10}), half, delta=D("0.01"))

    def test_north_dakota_tables(self):
        self.assertEqual(withholding("ND", D("1000"), 26, None), D("0"))
        self.assertEqual(withholding("ND", D("93600"), 1, None), D("702"))
        self.assertEqual(withholding("ND", D("200000"), 1, None, "mfj"), D("2952"))


class ThirdBatchTests(unittest.TestCase):
    def test_california_published_examples(self):
        answers = {"allowances": 4}
        self.assertEqual(withholding("CA", D("2400"), 24, answers, "mfj"), D("4.13"))
        self.assertEqual(withholding("CA", D("4750"), 12, answers, "mfj"), D("7.17"))
        self.assertEqual(withholding("CA", D("300"), 52, None), D("0.00"))  # under the low income exemption

    def test_new_york_published_example_and_limit(self):
        self.assertAlmostEqual(withholding("NY", D("50000"), 12, {"exemptions": 3}), D("3576.63"), delta=D("0.02"))
        with self.assertRaises(StateWithholdingError):
            withholding("NY", D("200000"), 12, None)

    def test_arkansas_published_example(self):
        self.assertEqual(withholding("AR", D("2127"), 12, {"exemptions": 2}), D("36.50"))

    def test_south_carolina_published_example(self):
        self.assertEqual(withholding("SC", D("750"), 52, {"allowances": 3}), D("10.58"))

    def test_oregon_published_example(self):
        # $25,000 a year, federal $1,000, no allowances: $1,789 a year
        self.assertEqual(withholding("OR", D("25000"), 1, None, federal=D("1000")), D("1789"))
        with self.assertRaises(StateWithholdingError):
            withholding("OR", D("1000"), 26, None)

    def test_rhode_island_vermont_minnesota_idaho(self):
        # RI: 2195*52 - 1000 = 113140 -> 3076.88 + 4.75% of 31090
        self.assertEqual(withholding("RI", D("2195"), 52, {"exemptions": 1}), D("87.57"))
        self.assertEqual(withholding("VT", D("54676"), 1, None), D("1700.20"))
        self.assertEqual(withholding("MN", D("38010"), 1, None), D("1782.09"))
        self.assertEqual(withholding("ID", D("26100"), 1, None), D("530.00"))


class FourthBatchTests(unittest.TestCase):
    def test_maine_published_examples(self):
        self.assertEqual(withholding("ME", D("300"), 52, {"allowances": 2}), D("0"))
        self.assertEqual(withholding("ME", D("1000"), 52, {"allowances": 2}), D("32"))
        self.assertEqual(withholding("ME", D("4500"), 52, {"allowances": 2}, "mfj"), D("256"))

    def test_iowa_published_examples(self):
        self.assertEqual(withholding("IA", D("2100"), 26, {"allowance_amount": "40"}), D("59.26"))
        self.assertEqual(withholding("IA", D("2100"), 26, {"allowance_amount": "80", "spouse_no_income": 1}, "mfj"),
                         D("38.72"))
        self.assertEqual(withholding("IA", D("2100"), 26, {"allowance_amount": "160"}, "hoh"), D("45.15"))

    def test_connecticut_tables(self):
        # code A at $52,000: (2,000 + 5.5% of 2,000 + 25 add-back) x 0.98
        self.assertEqual(withholding("CT", D("52000"), 1, None), D("2092.30"))
        self.assertEqual(withholding("CT", D("12000"), 1, None), D("0.00"))
        with self.assertRaises(StateWithholdingError):
            withholding("CT", D("1000"), 52, {"code": "Z"})

    def test_new_jersey_rate_tables(self):
        self.assertEqual(withholding("NJ", D("52000"), 1, {"exemptions": 0}), D("1527.00"))
        self.assertEqual(withholding("NJ", D("101000"), 1, {"exemptions": 1, "rate": "E"}), D("4370.00"))
        self.assertEqual(withholding("NJ", D("50000"), 1, None, "mfj"), D("900.00"))  # rate B

    def test_mississippi_formula(self):
        # 52,000 - 2,300 - 6,000 = 43,700; 4% above 10,000 = 1,348; /52 = 25.92
        self.assertEqual(withholding("MS", D("1000"), 52, {"exemption_amount": "6000"}), D("26"))

    def test_ohio_uses_the_formula_in_force_on_the_pay_date(self):
        self.assertEqual(withholding("OH", D("26050"), 1, None, pay_date="2026-09-01"), D("416.80"))
        self.assertEqual(withholding("OH", D("26050"), 1, None, pay_date="2026-07-31"), D("462.39"))
        with self.assertRaises(StateWithholdingError):
            withholding("OH", D("1000"), 52, None)

    def test_west_virginia_tables_and_date(self):
        self.assertEqual(withholding("WV", D("7500"), 1, None, pay_date="2026-07-01"), D("158"))
        self.assertEqual(withholding("WV", D("10000"), 1, {"one_earner": 1}, pay_date="2026-07-01"), D("211"))
        with self.assertRaises(StateWithholdingError):
            withholding("WV", D("1000"), 52, None, pay_date="2026-01-05")


class FifthBatchTests(unittest.TestCase):
    def test_montana_published_examples(self):
        self.assertEqual(withholding("MT", D("1375"), 24, None), D("33"))
        self.assertEqual(withholding("MT", D("2950"), 26, {"both_work": 1}, "mfj"), D("114"))
        self.assertEqual(withholding("MT", D("5950"), 26, None, "mfj"), D("232"))
        self.assertEqual(withholding("MT", D("4950"), 26, None, "hoh"), D("201"))

    def test_hawaii_published_example(self):
        self.assertEqual(withholding("HI", D("500"), 52, {"allowances": 3}), D("9.58"))

    def test_indiana_state_and_county(self):
        # The notice's example: $800 weekly, exemptions of 96.15 + 115.39 + 115.38; 2026 state rate 2.95%.
        # The notice rounds 86.54 and 28.85 separately; together four dependents are 115.38.
        answers = {"exemptions": 5, "dependents": 4, "adopted": 2, "local_rate": "1"}
        self.assertEqual(withholding("IN", D("800"), 52, answers), D("13.96") + D("4.73"))
        for bad in (None, {"exemptions": 1}, {"local_rate": "4"}):
            with self.assertRaises(StateWithholdingError):
                withholding("IN", D("800"), 52, bad)

    def test_north_carolina_rate_and_deductions(self):
        # The NC-30 example's net wages of $108.65, at the 2026 rate of 4.09%, rounded to a whole dollar.
        self.assertEqual(withholding("NC", D("450"), 52, {"allowances": 2}), D("4"))
        self.assertEqual(withholding("NC", D("5000"), 12, None), D("161"))
        self.assertEqual(withholding("NC", D("5000"), 12, None, "hoh"), D("139"))
        self.assertEqual(withholding("NC", D("200"), 52, None), D("0"))

    def test_maryland_needs_the_county_rate(self):
        # $1,000 a week single at 3.20%: taxable 52,000 - 3,400 = 48,600 at 4.75% + 3.20%
        self.assertEqual(withholding("MD", D("1000"), 52, {"local_rate": "3.20"}), D("74.30"))
        with self.assertRaises(StateWithholdingError):
            withholding("MD", D("1000"), 52, None)
