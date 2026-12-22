"""The built-in test company on the real engine."""
import os
import tempfile
import unittest
from pathlib import Path


@unittest.skipUnless(os.environ.get("AERA_RUN_NATIVE") == "1", "AERA_RUN_NATIVE is not set")
class NativeSampleCompanyTests(unittest.TestCase):
    def test_the_sample_company_builds_and_reports(self):
        from aera.ui import sample_company, services
        with tempfile.TemporaryDirectory() as folder:
            engine = services.engine_from_environment(Path(folder) / "stage")
            self.assertIsNotNone(engine)
            workspace = sample_company.create(Path(folder) / "Test.aera", engine)
            report = services.run_report(workspace, "balance_sheet", "2025-01-01", "2026-12-31")
            self.assertEqual(report.state, "ok", report.reason)
            self.assertEqual({r.journal_status for r in services.pay_runs(workspace)}, {"posted native"})
