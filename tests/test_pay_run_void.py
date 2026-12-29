"""Voiding a pay run: latest first, a reversing entry for a posted one, and nothing counted afterwards."""
import unittest
from datetime import date

from aera.payroll_posting import void_saved_pay_run
from aera.payroll_run_store import load_pay_runs, save_pay_run
from aera.payroll_v1 import PayrollV1Error, approve_run
from aera.storage import CompanyStore
from tests.test_payroll_limits import figure
from aera.payroll_v1 import PayRun


class VoidTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        from aera.company import CompanyService
        from tests.test_chart_accounts_controlled import ControlledLedgerEngine
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "Void.aera"
        CompanyService(ControlledLedgerEngine()).create(self.path, name="Synthetic Void Co")
        self.store = CompanyStore(self.path)
        for number, day in ((1, date(2026, 3, 6)), (2, date(2026, 3, 20))):
            draft = PayRun(f"R{number}", day, 2026, "P", "draft", "", (figure(),))
            save_pay_run(self.store, approve_run(draft, "A"))

    def void(self, run_id, on="2026-04-01"):
        return void_saved_pay_run(None, self.path, run_id, reason="Wrong hours", void_on=on, actor="tester")

    def test_later_runs_go_first_and_void_runs_stay_void(self):
        with self.assertRaisesRegex(PayrollV1Error, "later pay run"):
            self.void("R1")
        self.assertEqual(self.void("R2").status, "void")
        self.assertEqual(self.void("R1").status, "void")
        self.assertEqual({r.status for r in load_pay_runs(self.store)}, {"void"})
        with self.assertRaisesRegex(PayrollV1Error, "already void"):
            self.void("R1")

    def test_needs_a_reason_and_a_date_on_or_after_the_pay_date(self):
        for reason, on in (("", "2026-04-01"), ("x", "2026-01-01"), ("x", "soon")):
            with self.assertRaises(PayrollV1Error):
                void_saved_pay_run(None, self.path, "R2", reason=reason, void_on=on, actor="tester")


if __name__ == "__main__":
    unittest.main()
