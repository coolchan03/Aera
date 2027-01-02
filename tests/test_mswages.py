"""Mississippi MDES ICESA wage file (UIWAGE.TXT), from the 02/2012 layout's Appendix A. Synthetic data only."""
import unittest
from datetime import date
from decimal import Decimal as D

from aera import mswages
from aera.payroll_v1 import EmployeeInput, StateRules, W4Inputs, approve_run, run_payroll


def run(gross="3000", pay_date=date(2026, 4, 17), employee="E1"):
    worker = EmployeeInput(employee, "Test Worker", "MS", "single", 26, None, D(0), None, D(gross), D(80), D("1.5"),
                           W4Inputs(False, D(0), D(0), D(0), D(0)), suta_rate=D("1.0"),
                           period_start="2026-04-06", period_end="2026-04-19")
    return approve_run(run_payroll("R1", pay_date, [worker], "P", 2026, StateRules()), "A")


class MississippiWageFileTests(unittest.TestCase):
    def test_each_field_sits_at_its_position(self):
        payroll = run()
        result = payroll.results[0]
        data = mswages.wage_file([payroll], 2, {"state_id": "12-34567-890"},
                                 {"E1": {"ssn": "000-00-0001", "first": "Test", "last": "o'neil, jr"}})
        self.assertTrue(data.endswith(b"\r\n"))
        record = data.decode()[:-2]
        self.assertEqual(len(record), 275)
        at = lambda first, last: record[first - 1:last]
        self.assertEqual(at(1, 1), "S")
        self.assertEqual(at(2, 10), "000000001")
        self.assertEqual(at(11, 30), "O'NEIL JR".ljust(20))
        self.assertEqual(at(31, 42), "TEST".ljust(12))
        self.assertEqual(at(44, 45), "28")
        # 3,000.00 of wages in Q2, all under the 14,000 wage base: gross, UI total and UI taxable are 300000 cents.
        self.assertEqual((at(50, 63), at(64, 77), at(78, 91), at(92, 105)),
                         ("00000000300000", "00000000300000", "00000000000000", "00000000300000"))
        self.assertEqual(at(143, 146), "UTAX")
        self.assertEqual(at(147, 161), "1234567890".ljust(15))
        self.assertEqual(at(177, 190), f"{int(result.state_wages * 100):014d}")
        self.assertEqual(at(191, 204), f"{int(result.state_income_tax * 100):014d}")
        self.assertEqual(at(210, 210), "0")
        self.assertEqual(at(212, 214), "100")  # the April pay period includes the 12th; May and June have no run
        self.assertEqual(at(215, 220), "062026")

    def test_missing_details_and_empty_quarters_are_refused(self):
        payroll = run()
        with self.assertRaisesRegex(mswages.MsWagesError, "account number"):
            mswages.wage_file([payroll], 2, {"state_id": "123"}, {})
        with self.assertRaisesRegex(mswages.MsWagesError, "Social Security"):
            mswages.wage_file([payroll], 2, {"state_id": "1234567890"}, {"E1": {"first": "A", "last": "B"}})


if __name__ == "__main__":
    unittest.main()
