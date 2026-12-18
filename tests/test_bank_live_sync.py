"""Live SimpleFIN sync into a company file, against the local fixture server only (synthetic data).
The access URL is supplied per call or from an environment variable; it is never written to the company file."""
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from aera import bank_review
from aera.bank_review import BankReviewError, access_url_from_environment
from aera.company import CompanyService
from aera.storage import CompanyStore
from aera.simplefin import SimpleFinAdapter
from aera.ui.demo import DemoEngine

USER, SECRET = "synthetic-user", "synthetic-secret-value"
DAY1 = 1767398400   # 2026-01-03 00:00 UTC
DAY2 = 1767484800   # 2026-01-04 00:00 UTC
PAYLOAD = {"errors": [], "accounts": [{"id": "acct-A", "name": "Synthetic checking", "currency": "USD",
                                       "balance": "0", "balance-date": DAY2, "transactions": [
    {"id": "fx-1", "posted": DAY1, "amount": "-12.34", "description": "Synthetic vendor", "pending": False},
    {"id": "fx-2", "posted": DAY2, "amount": "40.00", "description": "Synthetic receipt", "pending": False},
    {"id": "fx-3", "posted": DAY2, "amount": "1.00", "description": "Pending", "pending": True}]}]}


class _Fixture(BaseHTTPRequestHandler):
    def do_GET(self):
        route = urlsplit(self.path).path.strip("/").split("/")[0]
        if route == "ok":
            status, body = 200, json.dumps(PAYLOAD)
        elif route == "auth":
            status, body = 401, "{}"
        elif route == "rate":
            status, body = 429, "{}"
        elif route == "malformed":
            status, body = 200, "<not json>"
        else:
            status, body = 500, "{}"
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        return


class LiveSyncTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Fixture)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.path = Path(self.folder.name) / "Live sync.aera"
        CompanyService(DemoEngine()).create(self.path, name="Synthetic live sync")
        self.store = CompanyStore(self.path)

    def tearDown(self):
        self.folder.cleanup()

    def url(self, route):
        return f"http://{USER}:{SECRET}@127.0.0.1:{self.port}/{route}/simplefin"

    def sync(self, route, **kwargs):
        return bank_review.sync_simplefin(self.store, access_url=self.url(route), bank_account_id="a" * 32,
                                          since="2026-01-01", granted_by="synthetic-owner",
                                          adapter=SimpleFinAdapter(allow_local_http=True), **kwargs)

    def test_sync_saves_new_lines_and_reports_counts(self):
        counts = self.sync("ok")
        self.assertEqual(counts["added"], 2)
        self.assertEqual(counts["duplicates"], 0)
        self.assertEqual(counts["unmatched"], 2)
        book = bank_review.read_book(self.store)
        self.assertEqual([line.provider_id for line in book.lines], ["fx-1", "fx-2"])

    def test_repeat_sync_adds_nothing_and_counts_duplicates(self):
        self.sync("ok")
        counts = self.sync("ok")
        self.assertEqual(counts["added"], 0)
        self.assertEqual(counts["duplicates"], 2)
        self.assertEqual(len(bank_review.read_book(self.store).lines), 2)

    def test_access_url_and_secret_are_not_written_to_the_company_file(self):
        self.sync("ok")
        raw = self.path.read_bytes() + b"".join(p.read_bytes() for p in self.path.parent.glob("*.aera*")
                                                 if p.is_file() and p != self.path)
        self.assertNotIn(SECRET.encode(), raw)
        self.assertNotIn(f"127.0.0.1:{self.port}".encode(), raw)

    def test_missing_url_is_refused_and_nothing_is_saved(self):
        with self.assertRaises(BankReviewError):
            bank_review.sync_simplefin(self.store, access_url="", bank_account_id="a" * 32,
                                       since="2026-01-01", granted_by="synthetic-owner")
        self.assertIsNone(bank_review.read_book(self.store))

    def test_every_failure_shows_its_message_and_saves_nothing(self):
        messages = {}
        for route in ("auth", "rate", "malformed", "server"):
            with self.assertRaises(BankReviewError) as ctx:
                self.sync(route)
            messages[route] = str(ctx.exception)
            self.assertNotIn(SECRET, messages[route])
        self.assertIsNone(bank_review.read_book(self.store))
        self.assertEqual(len(set(messages.values())), 4, messages)
        self.assertIn("rejected", messages["auth"].lower())
        self.assertIn("rate limit", messages["rate"].lower())
        self.assertIn("not valid json", messages["malformed"].lower())

    def test_unreachable_service_reports_a_network_error(self):
        with self.assertRaises(BankReviewError) as ctx:
            bank_review.sync_simplefin(self.store, access_url=f"http://{USER}:{SECRET}@127.0.0.1:1/simplefin",
                                       bank_account_id="a" * 32, since="2026-01-01", granted_by="synthetic-owner",
                                       adapter=SimpleFinAdapter(allow_local_http=True))
        self.assertIn("could not reach", str(ctx.exception).lower())
        self.assertIsNone(bank_review.read_book(self.store))


class EnvironmentUrlTests(unittest.TestCase):
    def test_reads_the_named_variable_from_a_given_mapping(self):
        self.assertEqual(access_url_from_environment({"AERA_SIMPLEFIN_ACCESS_URL": "https://u:p@h/x"}),
                         "https://u:p@h/x")

    def test_missing_or_blank_variable_gives_none(self):
        self.assertIsNone(access_url_from_environment({}))
        self.assertIsNone(access_url_from_environment({"AERA_SIMPLEFIN_ACCESS_URL": "   "}))
