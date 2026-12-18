import json
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from decimal import Decimal as D
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

from aera.company import CompanyService
from aera.feeds import Consent, Credential
from aera.simplefin import SimpleFinAdapter
from aera.storage import CompanyStore
from aera.company_records import load_state
from aera.records_store import decode_records
from aera.user_flows import (bank_feed_flow, create_invoice_flow, invoice_state, reports_flow)
from aera.models import AccountView, BookView
from aera.engine import NativeResult


class WorkflowOnlyEngine:
    """Controlled test double: fixed two-account book; never a ledger substitute."""
    @staticmethod
    def view(metadata):
        identity = metadata["company_id"]
        return BookView(identity, "USD", 100, (
            AccountView("a" * 32, identity, "USD", 100, "BANK"),
            AccountView("b" * 32, identity, "USD", 100, "INCOME"),
        ))

    def create(self, profile, template):
        from dataclasses import asdict
        return NativeResult(b"TEST-ONLY-NOT-GNUCASH", self.view(asdict(profile)))

    def inspect(self, payload, metadata):
        return NativeResult(payload, self.view(metadata))

    def post(self, payload, metadata, posting):
        return NativeResult(b"TEST-ONLY-POSTED-" + posting.command_id.encode("ascii"),
                            self.view(metadata), uuid4().hex)

BANK, INCOME = "a" * 32, "b" * 32
POSTED = int(datetime(2026, 1, 3, tzinfo=timezone.utc).timestamp())
FEED = {"errors": [], "accounts": [{"id": "acct-A", "transactions": [
    {"id": "tx-1", "posted": POSTED, "amount": "-12.34", "description": "Synthetic vendor", "pending": False},
    {"id": "tx-3", "posted": POSTED, "amount": "5.00", "description": "Interest", "pending": False}]}]}


class _Feed(BaseHTTPRequestHandler):
    def do_GET(self):
        data = json.dumps(FEED).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        return


class _Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Feed)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        root = Path(__file__).resolve().parents[1] / ".runtime"
        root.mkdir(exist_ok=True)
        self.folder = tempfile.TemporaryDirectory(prefix="user-flow-", dir=root)
        self.addCleanup(self.folder.cleanup)
        self.service = CompanyService(WorkflowOnlyEngine())
        self.path = Path(self.folder.name) / "Flows.aera"
        self.service.create(self.path, name="Synthetic flows")
        self.company_id = CompanyStore(self.path).read().metadata["company_id"]
        port = self.server.server_address[1]
        self.cred = Credential("simplefin", f"http://user:secret@127.0.0.1:{port}/simplefin")
        self.consent = Consent("simplefin", "synthetic-owner", "read-transactions")

    def run_feed(self):
        return bank_feed_flow(self.service, self.path, adapter=SimpleFinAdapter(allow_local_http=True),
                              credential=self.cred, consent=self.consent, since="2026-01-01",
                              bank_account_id=BANK, category_account_id=INCOME,
                              batch_id="00000000-0000-0000-0000-0000000000b1", actor="synthetic-test")


class BankFeedFlowTests(_Base):
    def test_first_run_posts_each_new_row_once_and_saves_sync_state(self):
        summary = self.run_feed()
        self.assertEqual(summary["fetched"], 2)
        self.assertEqual(summary["recorded"], 2)
        self.assertEqual(CompanyStore(self.path).read().generation, 2)
        self.assertEqual(len(decode_records(CompanyStore(self.path).load_records())["postings"]), 2)

    def test_second_run_of_the_same_batch_changes_nothing(self):
        self.run_feed()
        before = CompanyStore(self.path).read().generation
        text_before = CompanyStore(self.path).load_records()
        summary = self.run_feed()
        self.assertEqual(summary["recorded"], 0)
        self.assertEqual(CompanyStore(self.path).read().generation, before)
        self.assertEqual(CompanyStore(self.path).load_records(), text_before)

    def test_replaying_a_batch_with_lost_sync_state_returns_existing_receipts(self):
        from aera.company_records import update_group
        self.run_feed()
        before = CompanyStore(self.path).read().generation
        update_group(CompanyStore(self.path), "feeds", dict, lambda s: ({"known": {}}, None))
        summary = self.run_feed()
        self.assertEqual(CompanyStore(self.path).read().generation, before)
        self.assertEqual(len(decode_records(CompanyStore(self.path).load_records())["postings"]), 2)
        self.assertEqual(summary["submitted"], 2)
        self.assertEqual(summary["recorded"], 0)  # receipts returned; no new postings recorded


class InvoiceFlowTests(_Base):
    def test_invoice_payment_deposit_and_aging_survive_reopen(self):
        create_invoice_flow(self.path, [
            ("create", "AR", "INV-1", "cust-1", "1000.00", "2026-01-05"),
            ("create", "AR", "INV-2", "cust-1", "200.00", "2026-02-20"),
            ("pay", "INV-1", "PAY-1", "300.00"),
            ("deposit", "cust-1", "500.00", "15.00", "DEP-1"),
        ])
        before = invoice_state(self.path, "2026-03-31", (30, 60))
        after = invoice_state(self.path, "2026-03-31", (30, 60))
        self.assertEqual(before, after)
        self.assertEqual(before["balances"]["INV-1"], "200.00")  # 700 open, cleared by 500 gross
        self.assertEqual(before["balances"]["INV-2"], "200.00")
        self.assertEqual(before["ar"]["cust-1"]["total"], "400.00")
        self.assertEqual(before["fees"][0]["fee"], "15.00")


class ReportsFlowTests(_Base):
    def test_reports_run_from_saved_postings_and_snapshot_verifies_after_reopen(self):
        self.run_feed()
        out = reports_flow(self.service, self.path, start="2026-01-01", end="2026-12-31",
                           account_types={BANK: "BANK", INCOME: "INCOME"}, definition_id="def-pnl")
        self.assertEqual(out["pnl"]["net_income"], "-7.34")
        self.assertIn("<table", out["html"])
        self.assertIn(INCOME, out["csv"])
        self.assertTrue(out["tb_balanced"])
        reopened = reports_flow(self.service, self.path, start="2026-01-01", end="2026-12-31",
                                account_types={BANK: "BANK", INCOME: "INCOME"}, definition_id="def-pnl",
                                save_snapshot=False)
        self.assertEqual(reopened["pnl"], out["pnl"])
        snap = load_state(CompanyStore(self.path))["snapshots"][0]
        self.assertTrue(snap.verify())
