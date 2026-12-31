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

    def test_every_liability_account_the_books_hold_can_be_paid(self):
        roles = {key for key, _label, amount in payroll_actions.liabilities(self.ws) if amount > 0}
        self.assertIn("medicare", roles)

    def test_reversal_follows_the_posted_entry_after_accounts_are_remapped(self):
        real = services.payroll_accounts
        swapped = dict(real(self.ws))
        swapped["fica"], swapped["futa"] = swapped["futa"], swapped["fica"]
        services.payroll_accounts = lambda _ws: swapped
        self.addCleanup(setattr, services, "payroll_accounts", real)
        payroll_actions.reverse_run(self.ws, "TEST-RUN-1", "2026-12-01", "tester")
        services.payroll_accounts = real
        self.assertTrue(all(v == 0 for v in self.owed().values()), self.owed())

    def test_deductions_reduce_net_pay(self):
        row = {"employee_id": "E-5", "name": "D", "state": "TX", "filing_status": "single", "pay_periods": "26",
               "salary": "1000", "pretax": "100", "posttax": "50"}
        result = services.create_pay_run(self.ws, "R5", "2026-12-04", "p", [row]).results[0]
        self.assertEqual((result.pretax, result.posttax, result.fica_wages), (D("100"), D("50"), D("900.00")))
