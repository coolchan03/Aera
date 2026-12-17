import base64
import json
import threading
import unittest
from datetime import datetime, timezone
from decimal import Decimal as D
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from aera.feed_import import feed_to_rows
from aera.feeds import Consent, Credential, FeedError, sync_feed
from aera.import_posting import ReviewedRow, build_commands
from aera.simplefin import PlaidFeed, SimpleFinAdapter

USER, SECRET = "synthetic-user", "synthetic-secret"
POSTED_1 = int(datetime(2026, 1, 3, tzinfo=timezone.utc).timestamp())
PAYLOAD = {
    "errors": [],
    "accounts": [{
        "id": "acct-A", "name": "Synthetic checking", "currency": "USD",
        "balance": "100.00", "balance-date": POSTED_1,
        "transactions": [
            {"id": "tx-1", "posted": POSTED_1, "amount": "-12.34", "description": "Synthetic vendor", "pending": False},
            {"id": "tx-2", "posted": POSTED_1, "amount": "100.00", "description": "Pending item", "pending": True},
        ]},
        {"id": "acct-B", "name": "Synthetic savings", "currency": "USD", "balance": "5.00",
         "balance-date": POSTED_1,
         "transactions": [{"id": "tx-3", "posted": POSTED_1, "amount": "5.00", "description": "Interest", "pending": False}]}],
}
ERROR_PAYLOAD = {"errors": ["Synthetic outage for test"], "accounts": []}


class _Handler(BaseHTTPRequestHandler):
    seen = []

    def do_GET(self):
        parts = urlsplit(self.path)
        _Handler.seen.append({"path": parts.path, "query": parse_qs(parts.query),
                              "auth": self.headers.get("Authorization")})
        body = ERROR_PAYLOAD if parts.path.startswith("/error") else PAYLOAD
        data = json.dumps(body).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        return


class SimpleFinFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def access_url(self, path="/simplefin"):
        return f"http://{USER}:{SECRET}@127.0.0.1:{self.port}{path}"

    def adapter(self):
        return SimpleFinAdapter(allow_local_http=True)

    def consent(self):
        return Consent("simplefin", "synthetic-owner", "read-transactions")

    def test_sync_returns_exact_unpending_transactions(self):
        cred = Credential("simplefin", self.access_url())
        result = sync_feed(self.adapter(), cred, self.consent(), {}, since="2026-01-01")
        self.assertEqual([t.provider_id for t in result.new], ["tx-1", "tx-3"])
        self.assertEqual(result.new[0].amount, D("-12.34"))
        self.assertEqual(result.new[0].date, "2026-01-03")

    def test_request_uses_basic_auth_from_the_access_url_and_a_start_date(self):
        _Handler.seen.clear()
        sync_feed(self.adapter(), Credential("simplefin", self.access_url()), self.consent(), {}, since="2026-01-01")
        request = _Handler.seen[-1]
        self.assertEqual(request["path"], "/simplefin/accounts")
        expected = "Basic " + base64.b64encode(f"{USER}:{SECRET}".encode()).decode()
        self.assertEqual(request["auth"], expected)
        self.assertIn("start-date", request["query"])

    def test_repeat_sync_classifies_seen_transactions_as_duplicates(self):
        cred = Credential("simplefin", self.access_url())
        first = sync_feed(self.adapter(), cred, self.consent(), {}, since="2026-01-01")
        second = sync_feed(self.adapter(), cred, self.consent(), first.known, since="2026-01-01")
        self.assertEqual(second.new, ())
        self.assertEqual(len(second.duplicates), 2)

    def test_provider_errors_are_surfaced_without_the_secret(self):
        cred = Credential("simplefin", self.access_url("/error"))
        with self.assertRaises(FeedError) as ctx:
            sync_feed(self.adapter(), cred, self.consent(), {}, since="2026-01-01")
        self.assertIn("Synthetic outage", str(ctx.exception))
        self.assertNotIn(SECRET, str(ctx.exception))

    def test_credential_repr_and_adapter_repr_hide_the_secret(self):
        cred = Credential("simplefin", self.access_url())
        self.assertNotIn(SECRET, repr(cred))
        self.assertNotIn(SECRET, str(cred))
        self.assertNotIn(SECRET, repr(self.adapter()))

    def test_remote_plain_http_is_refused(self):
        cred = Credential("simplefin", f"http://{USER}:{SECRET}@example.invalid/simplefin")
        with self.assertRaises(FeedError):
            sync_feed(SimpleFinAdapter(), cred, self.consent(), {}, since="2026-01-01")

    def test_feed_flows_through_import_rows_into_posting_commands(self):
        cred = Credential("simplefin", self.access_url())
        result = sync_feed(self.adapter(), cred, self.consent(), {}, since="2026-01-01")
        rows = feed_to_rows(result.new)
        reviewed = [ReviewedRow(r, "new", "acct-exp") for r in rows]
        commands = build_commands(reviewed, "00000000-0000-0000-0000-0000000000c1", "USD",
                                  "acct-bank", "00000000-0000-0000-0000-0000000000b1")
        self.assertEqual(len(commands), 2)
        self.assertEqual(commands[0].splits[0].value, "-12.34")
        self.assertEqual(commands[0].posted_on, "2026-01-03")


class PlaidStubTests(unittest.TestCase):
    def test_plaid_fails_closed(self):
        with self.assertRaises(NotImplementedError):
            PlaidFeed().fetch(Credential("plaid", "synthetic"), "2026-01-01")
