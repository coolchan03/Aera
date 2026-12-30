import unittest
from decimal import Decimal as D

from aera.ui.worksheet_logic import MileageSheet


class Tests(unittest.TestCase):
    def test_two_rates_in_one_year(self):
        data = {"vehicles": [["V1", "Synthetic van"]],
                "trips": [["T1", "V1", "2026-06-30", "100", "business", "0", "100"],
                          ["T2", "V1", "2026-07-01", "100", "business", "100", "200"]],
                "years": [["V1", "2026", "0", "200", "0.725/0.76", "IRS, 2026"]]}
        self.assertEqual(MileageSheet(None).compute(data)[0][-1], D("148.50"))
        data["years"][0][4] = "0.725"
        self.assertEqual(MileageSheet(None).compute(data)[0][-1], D("145.00"))


if __name__ == "__main__":
    unittest.main()
