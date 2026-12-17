import unittest
from decimal import Decimal as D

from aera.state_rates import base_state_rate, StateRateError, STATE_RATES


class StateRateLookupTests(unittest.TestCase):
    def test_base_rate_is_exact_decimal_for_known_jurisdictions(self):
        self.assertEqual(base_state_rate("California"), D("6.00"))
        self.assertEqual(base_state_rate("Missouri"), D("4.225"))
        self.assertEqual(base_state_rate("District of Columbia"), D("6.00"))

    def test_zero_rate_states_are_zero_not_missing(self):
        self.assertEqual(base_state_rate("Oregon"), D("0"))

    def test_unknown_jurisdiction_is_rejected_not_defaulted(self):
        with self.assertRaises(StateRateError):
            base_state_rate("Atlantis")

    def test_table_covers_51_jurisdictions(self):
        self.assertEqual(len(STATE_RATES), 51)


if __name__ == "__main__":
    unittest.main()
