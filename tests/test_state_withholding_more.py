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
        self.assertEqual(withholding("VA", D("2476"), 24, {"exemptions": 5}), D("100"))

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
