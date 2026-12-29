"""Employee change history and the quarterly state unemployment summary."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera.ui import sample_company, services
from aera.ui.worksheet_logic import FIELDS, EmployeesSheet, saved_pay_rows
from tests.test_chart_accounts_controlled import ControlledLedgerEngine


class HistoryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ws = sample_company.create(Path(folder.name) / "H.aera", ControlledLedgerEngine())

    def test_changes_are_kept_without_bank_numbers(self):
        sheet = EmployeesSheet(self.ws)
        row = ["Z1", "Synthetic Person"] + [""] * (len(FIELDS) - 2)
        sheet.before_save({"employees": [row]})
        data = {"employees": [row]}
        from aera.company_records import update_group
        from aera.storage import CompanyStore
        update_group(CompanyStore(self.ws.path), "employees_pay", dict, lambda _c: (data, None))
        changed = list(row)
        keys = [k for k, _l in FIELDS]
        changed[keys.index("salary")], changed[keys.index("bank_account")] = "2500", "123456"
        sheet.before_save({"employees": [changed]})
        text = [r[1] for r in sheet.compute({"employees": [changed]}) if r[0] == "Z1"]
        self.assertIn("Salary per pay: blank to 2500", text)
        self.assertIn("Bank account no. changed", text)
        self.assertNotIn("123456", " ".join(text))

    def test_unemployment_summary_counts_only_approved_runs(self):
        rows = saved_pay_rows(self.ws, "2026-12-18")
        services.create_pay_run(self.ws, "H-1", "2026-12-18", "Preparer", rows)
        report = lambda: services.run_report(self.ws, "unemployment", "2026-12-01", "2026-12-31").rows
        before = report()
        services.approve_pay_run(self.ws, "H-1", "Approver")
        after = report()
        self.assertGreater(sum(D(r[3]) for r in after[1:]), sum(D(r[3]) for r in before[1:]))
        self.assertEqual({r[1] for r in after[1:]}, {"2026 Q4"})

    def test_california_unemployment_wages_include_employer_hsa(self):
        from datetime import date
        from unittest import mock
        from aera.payroll_v1 import EmployeeResult, PayRun

        def run_for(state):
            gross, hsa = D("4000"), D("100")
            row = EmployeeResult("E1", "Synthetic Person", state, gross, D("0"), D("0"), gross - hsa,
                                 D("0"), D("0"), D("0"), D("0"), D("0"), D("0"), D("0"), D("0"), gross,
                                 suta_figured=True, hsa=hsa, employer_hsa=D("50"))
            return PayRun("R", date(2026, 5, 1), 2026, "Preparer", "approved", "Approver", (row,))

        with mock.patch("aera.payroll_run_store.load_pay_runs", return_value=[run_for("CA"), run_for("PA")]):
            rows = services.run_report(self.ws, "unemployment", "2026-01-01", "2026-12-31").rows
        wages = {r[0]: r[3] for r in rows[1:]}
        self.assertEqual(wages["CA"], "4050.00")  # 3900 FICA wages + 100 employee + 50 employer HSA
        self.assertEqual(wages["PA"], "3900.00")
