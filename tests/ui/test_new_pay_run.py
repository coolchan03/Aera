import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera.payroll_v1 import PayrollV1Error
from aera.ui import sample_company, services
from aera.ui.pay_run_dialog import COLUMNS, PayRunDialog
from aera.ui.shell import MainWindow
from tests.test_chart_accounts_controlled import ControlledLedgerEngine

APP = QApplication.instance() or QApplication([])

ROW = {"employee_id": "E-2", "name": "Second Test", "state": "IL", "filing_status": "single",
       "pay_periods": "52", "salary": "800", "il_line1": "2", "il_line2": "2"}


class NewPayRunTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.window = MainWindow(Path(folder.name) / "config", engine=ControlledLedgerEngine())
        self.addCleanup(self.window.close)
        self.window.workspace = sample_company.create(Path(folder.name) / "T.aera", ControlledLedgerEngine())

    def test_a_draft_run_is_saved_with_the_figured_taxes(self):
        run = services.create_pay_run(self.window.workspace, "RUN-2", "2026-12-04", "preparer", [ROW])
        self.assertEqual((run.status, run.results[0].state_income_tax), ("draft", D("32.13")))
        self.assertIn("RUN-2", [r.run_id for r in services.pay_runs(self.window.workspace)])

    def test_refusals_save_nothing(self):
        ws = self.window.workspace
        before = len(services.pay_runs(ws))
        for run_id, day, row in (("TEST-RUN-1", "2026-12-04", ROW), ("R", "not a date", ROW),
                                 ("R", "2027-01-08", ROW), ("R", "2026-12-04", dict(ROW, salary="abc")),
                                 ("R", "2026-12-04", dict(ROW, state="DE")), ("", "2026-12-04", ROW)):
            with self.assertRaises(PayrollV1Error):
                services.create_pay_run(ws, run_id, day, "preparer", [row])
        self.assertEqual(len(services.pay_runs(ws)), before)

    def test_the_dialog_collects_rows(self):
        dialog = PayRunDialog()
        for key, value in ROW.items():
            dialog.set_cell(0, key, value)
        dialog.add_row()
        self.assertEqual(dialog.rows(), [{**{k: "" for k, _ in COLUMNS}, **ROW}])

    def test_the_payroll_page_offers_it(self):
        self.window.open_page("payroll")
        page = self.window.tabs.currentWidget()
        self.assertEqual(page.new_button.text(), "New pay run...")
