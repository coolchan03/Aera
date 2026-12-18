"""CLI post-pay-run: same refusals and saved state as the service. Controlled engine (patched) for
the success and retry cases; the real GnuCash engine with a missing interpreter for the runtime case."""
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from aera.cli import main
from aera.engine import NativeRuntimeUnavailable
from aera.payroll_posting import PENDING, POSTED
from aera.payroll_run_store import load_pay_runs, save_pay_run
from aera.payroll_v1 import approve_run, run_payroll
from aera.storage import CompanyStore
from test_payroll_posting import account_ids
from test_payroll_posting_service import META, ControlledEngine
from test_payroll_v1 import emp, no_tax_confirmed


class CliPayRunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        folder = Path(self.tmp.name)
        self.path = folder / "payroll-cli.aera"
        CompanyStore.create(self.path, META, b"controlled fixture")
        self.accounts = account_ids()
        self.accounts_file = folder / "accounts.json"
        self.accounts_file.write_text(json.dumps(self.accounts), encoding="utf-8")
        draft = run_payroll("RUN-C1", date(2026, 6, 15), [emp()], "Preparer A", 2026, no_tax_confirmed())
        save_pay_run(CompanyStore(self.path), approve_run(draft, "Approver B"))
        self.engine = ControlledEngine(self.accounts)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *extra, engine=None, run_id="RUN-C1"):
        argv = ["--gnucash-python", str(Path(self.tmp.name) / "missing-python"), "post-pay-run", str(self.path),
                run_id, str(self.accounts_file), "--expected-generation", "0", "--actor", "cli-test"]
        argv += list(extra)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            if engine is not None:
                with mock.patch("aera.cli.GnuCashEngine", lambda *a, **k: engine):
                    status = main(argv)
            else:
                status = main(argv)
        return status, out.getvalue(), err.getvalue()

    def saved(self):
        return load_pay_runs(CompanyStore(self.path))[0]

    def test_post_without_approve_flag_is_refused_and_nothing_is_saved(self):
        status, _, err = self.run_cli(engine=self.engine)
        self.assertEqual(status, 2)
        self.assertIn("explicit approval", err)
        self.assertEqual(self.engine.posts, [])
        self.assertEqual(self.saved().journal_status, PENDING)

    def test_approved_post_saves_the_native_transaction_id(self):
        status, out, _ = self.run_cli("--approve", engine=self.engine)
        self.assertEqual(status, 0)
        result = json.loads(out)
        self.assertEqual((result["journal_status"], len(result["native_transaction_id"])), (POSTED, 32))
        self.assertEqual(self.saved().native_transaction_id, result["native_transaction_id"])

    def test_retry_makes_no_second_transaction(self):
        first_status, first_out, _ = self.run_cli("--approve", engine=self.engine)
        second_status, second_out, _ = self.run_cli("--approve", "--expected-generation", "1", engine=self.engine)
        self.assertEqual((first_status, second_status), (0, 0))
        self.assertEqual(json.loads(second_out)["native_transaction_id"], json.loads(first_out)["native_transaction_id"])
        self.assertEqual(len(self.engine.posts), 1)

    def test_missing_native_runtime_exits_3_and_leaves_the_run_pending(self):
        status, _, err = self.run_cli("--approve")
        self.assertEqual(status, 3)
        self.assertIn("native_runtime_unavailable", err)
        self.assertIn(PENDING, err)
        self.assertEqual(self.saved().journal_status, PENDING)
        self.assertEqual(self.saved().native_transaction_id, "")

    def test_runtime_error_from_the_engine_is_pending_not_posted(self):
        engine = ControlledEngine(self.accounts, NativeRuntimeUnavailable("down"))
        status, _, _ = self.run_cli("--approve", engine=engine)
        self.assertEqual(status, 3)
        self.assertEqual(self.saved().journal_status, PENDING)

    def test_missing_journal_accounts_are_refused(self):
        partial = dict(self.accounts)
        del partial["net_pay"]
        self.accounts_file.write_text(json.dumps(partial), encoding="utf-8")
        status, _, err = self.run_cli("--approve", engine=self.engine)
        self.assertEqual(status, 2)
        self.assertIn("missing journal accounts", err)
        self.assertEqual(self.engine.posts, [])

    def test_accounts_file_must_map_keys_to_strings(self):
        self.accounts_file.write_text(json.dumps(["not", "a", "mapping"]), encoding="utf-8")
        status, _, err = self.run_cli("--approve", engine=self.engine)
        self.assertEqual(status, 2)
        self.assertIn("Accounts JSON", err)

    def test_unknown_run_is_refused(self):
        status, _, err = self.run_cli("--approve", run_id="RUN-NONE", engine=self.engine)
        self.assertEqual(status, 2)
        self.assertIn("no saved pay run", err)
        self.assertEqual(self.engine.posts, [])


if __name__ == "__main__":
    unittest.main()
