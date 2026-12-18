import base64
import json
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from decimal import Decimal as D
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

from aera.company_records import (aging_summaries, load_state, update_group)
from aera.controls import Line, approve_adjusting_entry, propose_adjusting_entry
from aera.feed_import import feed_to_rows
from aera.feeds import Consent, Credential, sync_feed
from aera.import_posting import ReviewedRow, build_commands
from aera.reconciliation import ReconciliationHistory
from aera.simplefin import SimpleFinAdapter
from aera.storage import CompanyStore
from aera.definitions import DefinitionStore, ReportDefinition
from aera.budgets import BudgetBook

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


def new_company(folder):
    path = Path(folder) / "synthetic.aera"
    CompanyStore.create(path, {"company_id": str(uuid4())}, b"synthetic native bytes")
    return path


class ReopenBetweenStepsTests(unittest.TestCase):
    def test_reconciliation_history_persists_across_reopen(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            path = new_company(folder)
            def add(h):
                h.record(account_id="bank-1", statement_date="2026-01-31", ending_balance=D("100.00"),
                         difference=D("0.00"), cleared_ids=("t1",))
                return h, None
            update_group(CompanyStore(path), "reconciliation", ReconciliationHistory, add)
            def add2(h):
                h.record(account_id="bank-1", statement_date="2026-02-28", ending_balance=D("140.00"),
                         difference=D("0.00"), cleared_ids=("t2",))
                return h, None
            update_group(CompanyStore(path), "reconciliation", ReconciliationHistory, add2)
            history = load_state(CompanyStore(path))["reconciliation"]
            self.assertEqual([r.sequence for r in history.records("bank-1")], [1, 2])
            self.assertEqual(history.latest("bank-1").ending_balance, D("140.00"))

    def test_templates_budgets_collections_and_adjustments_each_survive_reopen(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            path = new_company(folder)
            definition = ReportDefinition(name="Q1", kind="profit_and_loss",
                                          periods=({"label": "Q1", "start": "2026-01-01", "end": "2026-03-31"},),
                                          group_by="", formulas=(), row_names=("a",))
            def save_template(store_obj):
                saved_store, _ = store_obj.save(definition)
                return saved_store, None
            update_group(CompanyStore(path), "templates", DefinitionStore, save_template)
            self.assertEqual(len(load_state(CompanyStore(path))["templates"].versions), 1)

            update_group(CompanyStore(path), "budgets", BudgetBook,
                         lambda b: (b.save("plan", {("rent", "2026-01"): D("1000.00")}, created_by="alice")[0], None))
            self.assertEqual(load_state(CompanyStore(path))["budgets"].latest("plan").lines[("rent", "2026-01")],
                             D("1000.00"))

            update_group(CompanyStore(path), "collections", dict, lambda c: ({**c, "INV-1": "reminded"}, None))
            self.assertEqual(load_state(CompanyStore(path))["collections"], {"INV-1": "reminded"})

            def propose(lst):
                p = propose_adjusting_entry("AJE-1", (Line("prepaid", D("-20.00")), Line("rent", D("20.00"))),
                                            "release", proposed_by="alice")
                return lst + [p], None
            update_group(CompanyStore(path), "adjustments", list, propose)
            def approve(lst):
                return [approve_adjusting_entry(lst[0], approver="bob")], None
            update_group(CompanyStore(path), "adjustments", list, approve)
            self.assertEqual(load_state(CompanyStore(path))["adjustments"][0].status, "approved")

    def test_empty_company_loads_empty_state(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            self.assertEqual(load_state(CompanyStore(new_company(folder))), {})


class ArApAgingFromFileTests(unittest.TestCase):
    def test_summaries_come_from_the_saved_book(self):
        from aera.ar_ap import ReceivablesBook
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            path = new_company(folder)
            def seed(book):
                book.create("AR", "INV-1", "cust-1", D("1000.00"), "2026-01-05")
                book.create("AR", "INV-2", "cust-1", D("200.00"), "2026-02-20")
                book.create("AP", "BILL-1", "vend-1", D("400.00"), "2026-02-01")
                return book, None
            update_group(CompanyStore(path), "receivables", ReceivablesBook, seed)
            def pay(book):
                book.pay("INV-1", "PAY-1", D("300.00"))
                book.pay("BILL-1", "PAY-A", D("150.00"))
                return book, None
            update_group(CompanyStore(path), "receivables", ReceivablesBook, pay)
            ar, ap = aging_summaries(CompanyStore(path), "2026-03-31", (30, 60))
            self.assertEqual(ar["cust-1"]["total"], D("900.00"))
            self.assertEqual(ar["cust-1"]["buckets"]["61+"], D("700.00"))
            self.assertEqual(ap["vend-1"]["total"], D("250.00"))


class BankFeedPathTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Feed)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def test_fetch_review_post_with_sync_state_saved_and_reopened(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            path = new_company(folder)
            port = self.server.server_address[1]
            cred = Credential("simplefin", f"http://user:secret@127.0.0.1:{port}/simplefin")
            consent = Consent("simplefin", "synthetic-owner", "read-transactions")
            known = load_state(CompanyStore(path)).get("feeds", {}).get("known", {})
            result = sync_feed(SimpleFinAdapter(allow_local_http=True), cred, consent, known, "2026-01-01")
            self.assertEqual(len(result.new), 2)
            update_group(CompanyStore(path), "feeds", lambda: {"known": {}},
                         lambda state: ({"known": dict(result.known)}, None))

            rows = feed_to_rows(result.new)
            reviewed = [ReviewedRow(r, "new", "acct-exp") for r in rows]
            commands = build_commands(reviewed, "00000000-0000-0000-0000-0000000000c1", "USD",
                                      "acct-bank", "00000000-0000-0000-0000-0000000000b1")
            self.assertEqual(len(commands), 2)
            self.assertEqual(commands[0].splits[0].value, "-12.34")

            saved_known = load_state(CompanyStore(path))["feeds"]["known"]
            self.assertEqual(saved_known, result.known)
            again = sync_feed(SimpleFinAdapter(allow_local_http=True), cred, consent, saved_known, "2026-01-01")
            self.assertEqual(again.new, ())
            self.assertEqual(len(again.duplicates), 2)
