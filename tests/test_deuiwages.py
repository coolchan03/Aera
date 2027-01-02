"""Delaware Division of Unemployment Insurance wage upload file (E and S records, 275 characters). Synthetic data."""
import unittest
from datetime import date
from decimal import Decimal as D

from aera import deuiwages
from aera.payroll_v1 import EmployeeInput, StateRules, W4Inputs, approve_run, run_payroll


def run(gross="2500", pay_date=date(2026, 8, 14)):
    worker = EmployeeInput("E1", "Test Worker", "DE", "single", 26, None, D(0), None, D(gross), D(80), D("1.5"),
                           W4Inputs(False, D(0), D(0), D(0), D(0)), suta_rate=D("1.0"),
                           period_start="2026-08-03", period_end="2026-08-16")
    return approve_run(run_payroll("R1", pay_date, [worker], "P", 2026, StateRules()), "A")


EMPLOYER = {"ein": "00-0000001", "de_ui_account": "123456", "name": "Sample Books, LLC"}
PEOPLE = {"E1": {"ssn": "000-00-0002", "first": "Test", "middle": "q", "last": "Worker-Smith", "de_weeks": "6"}}


class DelawareUiWageFileTests(unittest.TestCase):
    def test_each_field_sits_at_its_position(self):
        lines = deuiwages.wage_file([run()], 3, EMPLOYER, PEOPLE).decode().split("\r\n")
        self.assertEqual(lines[-1], "")
        employer, worker = lines[0], lines[1]
        self.assertEqual((len(employer), len(worker), len(lines)), (275, 275, 3))
        at = lambda record, first, last: record[first - 1:last]
        self.assertEqual(at(employer, 1, 1), "E")
        self.assertEqual(at(employer, 2, 5), "0926")
        self.assertEqual(at(employer, 6, 14), "000000001")
        self.assertEqual(at(employer, 17, 22), "123456")
        self.assertEqual(at(employer, 24, 73), "SAMPLE BOOKS LLC".ljust(50))
        self.assertEqual(at(employer, 161, 162), "25")
        self.assertEqual(at(worker, 1, 1), "S")
        self.assertEqual(at(worker, 2, 10), "000000002")
        self.assertEqual(at(worker, 11, 13), "TQ ")
        self.assertEqual(at(worker, 14, 37), "WORKER-SMITH".ljust(24))
        self.assertEqual(at(worker, 124, 125), "10")
        self.assertEqual(at(worker, 128, 131), "0926")
        self.assertEqual(at(worker, 132, 140), "000250000")  # 2,500.00 of wages as cents
        self.assertEqual(at(worker, 150, 151), "06")
        self.assertEqual(worker[151:], " " * 124)

    def test_missing_details_are_refused(self):
        payroll = run()
        with self.assertRaisesRegex(deuiwages.DeUiWagesError, "unemployment account"):
            deuiwages.wage_file([payroll], 3, dict(EMPLOYER, de_ui_account="12"), PEOPLE)
        with self.assertRaisesRegex(deuiwages.DeUiWagesError, "weeks worked"):
            deuiwages.wage_file([payroll], 3, EMPLOYER, {"E1": dict(PEOPLE["E1"], de_weeks="")})
        with self.assertRaisesRegex(deuiwages.DeUiWagesError, "too large"):
            deuiwages.wage_file([run(gross="12000000")], 3, EMPLOYER, PEOPLE)


if __name__ == "__main__":
    unittest.main()
