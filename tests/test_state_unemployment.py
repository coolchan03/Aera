"""State unemployment figures transcribed from the DOL report of July 2026."""
import unittest
from decimal import Decimal as D

from aera import state_unemployment as sui
from aera.payroll_v1 import NO_WAGE_INCOME_TAX_STATES


class UnemploymentTests(unittest.TestCase):
    def test_all_fifty_three_jurisdictions_are_present(self):
        self.assertEqual(len(sui.TABLE), 53)
        self.assertTrue(set(NO_WAGE_INCOME_TAX_STATES) <= set(sui.TABLE))
        for state, (base, low, high, new) in sui.TABLE.items():
            self.assertTrue(D("7000") <= base <= D("78200"), state)
            self.assertTrue(0 <= low < high <= D("15"), state)
            if new is not None:
                self.assertTrue(low <= new <= high, state)

    def test_values_checked_against_the_report(self):
        self.assertEqual(sui.info("TX"), (D("9000"), D("0.00"), D("6.00"), D("2.70")))
        self.assertEqual(sui.info("WA")[0], D("78200"))
        self.assertEqual(sui.info("NY"), (D("17600"), D("2.025"), D("9.825"), D("4.025")))
        self.assertIsNone(sui.info("UT")[3])

    def test_wages_above_the_base_are_not_taxed(self):
        self.assertEqual(sui.contribution("TX", "2000", "0", "2.7"), (D("2000"), D("54.00")))
        self.assertEqual(sui.contribution("TX", "2000", "8000", "2.7"), (D("1000"), D("27.00")))
        self.assertEqual(sui.contribution("TX", "2000", "9000", "2.7"), (D("0"), D("0.00")))

    def test_bad_input_is_refused(self):
        for args in (("ZZ", "1", "0", "1"), ("TX", "-1", "0", "1"), ("TX", "1", "0", "25")):
            with self.assertRaises(sui.UnemploymentError):
                sui.contribution(*args)
