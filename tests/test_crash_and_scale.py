"""Processes killed during draft saves and postings, an interrupted record after a post, and a large book."""
import os
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from unittest import mock

from aera.storage import CompanyStore

ROOT = Path(__file__).resolve().parents[1]
META = {"company_id": "11111111-1111-4111-8111-111111111111", "name": "Crash", "currency": "USD"}


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "c.aera"
        CompanyStore.create(self.path, dict(META), b"book")

    def die(self, body):
        script = "import os, sys\nfrom aera import storage\nstore = storage.CompanyStore(sys.argv[1])\n" \
                 + textwrap.dedent(body)
        env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
        self.assertEqual(subprocess.run([sys.executable, "-c", script, str(self.path)], env=env).returncode, 9)


class CrashTests(Base):
    def test_a_draft_save_killed_midway_keeps_the_previous_draft(self):
        CompanyStore(self.path).save_draft("d1", {"v": 1}, 0)
        self.die('''
            storage._now = lambda: os._exit(9)
            store.save_draft("d1", {"v": 2}, 1)
        ''')
        draft = CompanyStore(self.path).get_draft("d1")
        self.assertEqual((draft["revision"], draft["payload"]), (1, {"v": 1}))

    def test_a_publish_killed_midway_publishes_nothing(self):
        before = CompanyStore(self.path).read()
        self.die('''
            storage._now = lambda: os._exit(9)
            store.publish(expected_generation=store.read().generation,
                          command_id="22222222-2222-4222-8222-222222222222", request_hash="a" * 64,
                          native_payload=b"new book", actor="tester", posted_on=__import__("datetime").date(2026, 1, 2),
                          native_transaction_id="33333333-3333-4333-8333-333333333333")
        ''')
        after = CompanyStore(self.path).read()
        self.assertEqual((after.generation, after.native_payload), (before.generation, b"book"))


class RetryTests(unittest.TestCase):
    def test_retrying_after_a_crash_before_the_books_were_written_repairs_them(self):
        from aera.company_records import load_state
        from aera.ui import entry_service, sample_company, services
        from tests.test_chart_accounts_controlled import ControlledLedgerEngine
        with tempfile.TemporaryDirectory() as folder:
            ws = sample_company.create(Path(folder) / "T.aera", ControlledLedgerEngine())
            party = next(p for p in services.list_parties(ws) if p["kind"] == "customer")
            doc = services.create_document(ws, "AR", party["id"], "10.00", "2026-12-01")
            with mock.patch("aera.arap_posting.record_posting", side_effect=OSError("died")):
                with self.assertRaises(OSError):
                    services.post_document(ws, doc)
            services.post_document(ws, doc)
            found = [p for p in entry_service.saved_postings(ws) if p["description"] == f"Invoice {doc}"]
            self.assertEqual(len(found), 1)


class ScaleTests(unittest.TestCase):
    def test_reports_over_twenty_thousand_entries_finish(self):
        from aera.ui import report_view
        postings = [{"command_id": str(i), "posted_on": f"2026-{i % 12 + 1:02d}-15", "description": "x",
                     "splits": [["bank", "1.00"], ["sales", "-1.00"]]} for i in range(20000)]
        types = {"bank": "BANK", "sales": "INCOME"}
        start = time.monotonic()
        for kind in ("profit_and_loss", "balance_sheet", "trial_balance", "cash_flow"):
            result = report_view.build_report(kind, postings, start="2026-01-01", end="2026-12-31",
                                              types=types, names={}, demo=False, cash_accounts=["bank"])
            self.assertEqual(result.state, "ok", result.rows)
        self.assertLess(time.monotonic() - start, 30)
