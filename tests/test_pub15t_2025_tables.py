"""Check the 2025 Pub 15-T annual percentage-method schedules against the code.

Source: IRS Publication 15-T (2025), 2025 Percentage Method Tables for
Automated Payroll Systems (references/federal/irs/2025/p15t--2025.pdf,
SHA-256 dbf925980a6a79a291e9605808d5b29f0802f0e689d818b5e97e01f42c06fb94).

Each expected row is copied from the publication: (lower bound, rate).
"""
from decimal import Decimal as D
import unittest

from app.services import payroll_service as ps


# Standard withholding rate schedule, Annual Percentage Method, 2025.
STANDARD_2025 = {
    "single": [(0, "0"), (6400, "0.10"), (18325, "0.12"), (54875, "0.22"),
               (109750, "0.24"), (203700, "0.32"), (256925, "0.35"), (632750, "0.37")],
    "married": [(0, "0"), (17100, "0.10"), (40950, "0.12"), (114050, "0.22"),
                (223800, "0.24"), (411700, "0.32"), (518150, "0.35"), (768700, "0.37")],
    "head_of_household": [(0, "0"), (13900, "0.10"), (30900, "0.12"), (78750, "0.22"),
                          (117250, "0.24"), (211200, "0.32"), (264400, "0.35"), (640250, "0.37")],
}

# Form W-4 Step 2 checkbox schedule, single, 2025.
CHECKBOX_SINGLE_2025 = [(0, "0"), (7500, "0.10"), (13463, "0.12"), (31738, "0.22"),
                        (59175, "0.24"), (106150, "0.32"), (132763, "0.35"), (320675, "0.37")]


def _pairs(brackets):
    return [(D(str(lo)), D(str(rate))) for lo, rate in brackets]


class Pub15T2025ScheduleTests(unittest.TestCase):
    def test_standard_schedules_match_publication(self):
        for status, rows in STANDARD_2025.items():
            with self.subTest(status=status):
                self.assertEqual(ps._STANDARD_2025[status], _pairs(rows))

    def test_checkbox_single_matches_publication(self):
        self.assertEqual(ps._CHECKBOX_2025["single"], _pairs(CHECKBOX_SINGLE_2025))


class Pub15T2025WorkedExampleTests(unittest.TestCase):
    """Hand-computed annual tax, single, standard schedule, taxable 100000.00.

    The schedule rows are the bands' lower bounds: 0% below 6400, 10% from
    6400, 12% from 18325, 22% from 54875, and so on.

      10% on (18325 - 6400)        =  1192.50
      12% on (54875 - 18325)       =  4386.00
      22% on (100000 - 54875)      =  9927.50
      total                        = 15506.00
    """

    def test_single_standard_100000(self):
        tax = ps._tax_from_brackets(D("100000"), _pairs(STANDARD_2025["single"]))
        self.assertEqual(tax, D("15506.00"))


if __name__ == "__main__":
    unittest.main()
