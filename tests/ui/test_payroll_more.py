"""Reversing a run, paying payroll liabilities, and deductions on a pay run."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera.ui import payroll_actions, sample_company, services
from tests.test_chart_accounts_controlled import ControlledLedgerEngine

APP = QApplication.instance() or QApplication([])


class PayrollActionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ws = sample_company.create(Path(folder.name) / "T.aera", ControlledLedgerEngine())

    def owed(self):
        return {label: amount for _key, label, amount in payroll_actions.liabilities(self.ws)}

    def test_reversing_a_posted_run_clears_what_it_owed_and_drops_it_from_forms(self):
        self.assertTrue(any(v > 0 for v in self.owed().values()))
        payroll_actions.reverse_run(self.ws, "TEST-RUN-1", "2026-12-01", "tester")
        self.assertTrue(all(v == 0 for v in self.owed().values()), self.owed())
        self.assertEqual(services.pay_runs(self.ws)[0].status, "reversed")
        with self.assertRaises(ValueError):
            payroll_actions.reverse_run(self.ws, "TEST-RUN-1", "2026-12-01", "tester")

    def test_a_liability_can_be_paid_up_to_what_is_owed(self):
        key, label, amount = next(x for x in payroll_actions.liabilities(self.ws) if x[2] > 0)
        with self.assertRaises(ValueError):
            payroll_actions.pay_liability(self.ws, key, amount + 1, "Operating bank", "2026-12-15")
        payroll_actions.pay_liability(self.ws, key, amount, "Operating bank", "2026-12-15")
        self.assertEqual(self.owed()[label], 0)

    def test_deductions_reduce_net_pay(self):
        row = {"employee_id": "E-5", "name": "D", "state": "TX", "filing_status": "single", "pay_periods": "26",
               "salary": "1000", "pretax": "100", "posttax": "50"}
        result = services.create_pay_run(self.ws, "R5", "2026-12-04", "p", [row]).results[0]
        self.assertEqual((result.pretax, result.posttax, result.fica_wages), (D("100"), D("50"), D("900.00")))

    def test_massachusetts_annual_fica_deduction_cap_carries_across_saved_runs(self):
        row = {"employee_id": "E-MA", "name": "Synthetic MA Employee", "state": "MA",
               "filing_status": "single", "pay_periods": "1", "salary": "30000"}
        first = services.create_pay_run(self.ws, "MA-1", "2026-03-06", "p", [row]).results[0]
        second = services.create_pay_run(self.ws, "MA-2", "2026-03-13", "p", [row]).results[0]
        self.assertEqual((first.ss_employee, first.medicare_employee, first.state_income_tax),
                         (D("1860.00"), D("435.00"), D("1400.00")))
        # The first run used the full $2,000 cap, so the second run gets no FICA deduction.
        self.assertEqual(second.state_income_tax, D("1500.00"))
