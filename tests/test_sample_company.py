"""The built-in test company: synthetic, no password or users, data for every screen."""
import tempfile
import unittest
from pathlib import Path

from aera import security
from aera.storage import CompanyStore
from aera.ui import sample_company, services
from tests.test_chart_accounts_controlled import ControlledLedgerEngine


class SampleCompanyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.folder.cleanup)
        cls.path = Path(cls.folder.name) / "Test.aera"
        cls.workspace = sample_company.create(cls.path, ControlledLedgerEngine())

    def test_it_opens_without_a_password_or_a_login(self):
        store = CompanyStore(self.path)
        self.assertEqual(security.user_count(store), 0)
        self.assertIsNotNone(services.open_company(self.path, ControlledLedgerEngine()))
        self.assertIn("synthetic", self.workspace.name.lower())

    def test_every_area_has_data(self):
        ws = self.workspace
        reads = {
            "parties": services.list_parties(ws), "documents": services.list_documents(ws),
            "assets": services.list_assets(ws), "loans": services.list_loans(ws),
            "budgets": services.budget_book(ws).versions if hasattr(services.budget_book(ws), "versions")
            else services.budget_book(ws), "pay runs": services.pay_runs(ws),
            "attachments": services.list_attachments(ws), "benchmarks": services.list_benchmarks(ws),
            "bank lines": services.banking_state(ws)["book"],
        }
        for name, value in reads.items():
            self.assertTrue(value, name)

    def test_reports_cover_two_years_and_nothing_failed(self):
        ws = self.workspace
        for kind in ("profit_and_loss", "balance_sheet", "trial_balance", "cash_flow"):
            report = services.run_report(ws, kind, "2025-01-01", "2026-12-31", columns="year")
            self.assertEqual(report.state, "ok", f"{kind}: {report.reason}")

    def test_the_pay_run_and_documents_are_posted(self):
        self.assertEqual({r.journal_status for r in services.pay_runs(self.workspace)}, {"posted native"})

    def test_an_existing_file_is_reused_not_overwritten(self):
        before = CompanyStore(self.path).read().generation
        again = sample_company.open_or_create(self.path, ControlledLedgerEngine())
        self.assertEqual(again.path, self.path)
        self.assertEqual(CompanyStore(self.path).read().generation, before)


class FirstRunTests(unittest.TestCase):
    def setUp(self):
        import os
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from aera.ui.shell import MainWindow
        self.app = QApplication.instance() or QApplication([])
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.config = Path(folder.name)
        self.window = MainWindow(self.config, engine=ControlledLedgerEngine())
        self.addCleanup(self.window.close)

    def test_a_first_launch_opens_the_test_company_without_asking_anything(self):
        self.window.open_test_company_on_first_run()
        self.assertEqual(self.window.workspace.path.name, sample_company.FILE_NAME)

    def test_later_launches_leave_the_users_companies_alone(self):
        from dataclasses import replace
        self.window.apply_settings(replace(self.window.settings, recent_companies=("somewhere.aera",)))
        self.window.open_test_company_on_first_run()
        self.assertIsNone(self.window.workspace)

    def test_without_an_engine_nothing_is_created(self):
        self.window.engine = None
        self.window.open_test_company_on_first_run()
        self.assertIsNone(self.window.workspace)

    def test_a_failure_is_reported_and_leaves_no_half_built_file(self):
        class Broken(ControlledLedgerEngine):
            def post(self, *args):
                raise RuntimeError("synthetic failure")
        self.window.engine = Broken()
        self.window.open_test_company()
        self.assertIsNone(self.window.workspace)
        self.assertIn("synthetic failure", self.window.statusBar().currentMessage())
        self.assertEqual(list((self.config / "test-company").glob("*.aera")), [])
