"""A pay run is figured with the tables of the year it is paid in."""
import unittest
from decimal import Decimal as D

from aera import payroll_v1
from aera.ui import services
from aera.ui.worksheet_logic import saved_pay_rows
from tests import test_payroll_history as history


class Tests(unittest.TestCase):
    setUp = history.HistoryTests.setUp

    def run_on(self, run_id, day):
        rows = saved_pay_rows(self.ws, "2026-12-18")
        for row in rows:
            # Already at the 2026 Social Security wage base, but not yet at the 2027 one.
            row.update(state="TX", suta_wage_base="9000", prior_wages="184500", prior_deferrals="0")
        return services.create_pay_run(self.ws, run_id, day, "Preparer", rows, save=False)

    def test_year_follows_the_pay_date(self):
        old, new = self.run_on("Y-26", "2026-12-18"), self.run_on("Y-27", "2027-01-08")
        self.assertEqual((old.year, new.year), (2026, 2027))
        self.assertEqual(old.results[0].ss_employee, D("0.00"))
        self.assertGreater(new.results[0].ss_employee, D("0.00"))

    def test_a_2027_draft_figured_with_2026_tables_cannot_be_approved(self):
        good = self.run_on("Y-bad", "2027-01-08")
        bad = payroll_v1.PayRun(good.run_id, good.pay_date, 2026, good.preparer, "draft", "", good.results)
        with self.assertRaisesRegex(payroll_v1.PayrollV1Error, "wrong year"):
            payroll_v1.approve_run(bad, "Approver")


if __name__ == "__main__":
    unittest.main()
