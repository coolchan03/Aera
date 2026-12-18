"""SimpleFIN failure modes against the local fixture server only. Each failure class must produce its own
message, and none may include the access secret."""
import json
import socket
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from aera.feeds import Consent, Credential, FeedError, sync_feed
from aera.simplefin import (SimpleFinAdapter, SimpleFinAuthError, SimpleFinMalformedError,
                            SimpleFinNetworkError, SimpleFinProviderError, SimpleFinRateLimitError)

USER, SECRET = "synthetic-user", "synthetic-secret"


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        route = urlsplit(self.path).path.strip("/").split("/")[0]
        status, body = _ROUTES.get(route, (200, json.dumps({"errors": [], "accounts": []})))
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        return


_ROUTES = {
    "auth401": (401, "{}"),
    "auth403": (403, "{}"),
    "rate429": (429, "{}"),
    "payment402": (402, "{}"),
    "server500": (500, "{}"),
    "notjson": (200, "<html>maintenance</html>"),
    "badshape": (200, json.dumps({"errors": [], "accounts": "not-a-list"})),
    "badtx": (200, json.dumps({"errors": [], "accounts": [{"id": "a", "transactions": [
        {"id": "t1", "posted": 1767225600, "amount": "not-money", "description": "x"}]}]})),
    "provider": (200, json.dumps({"errors": ["Synthetic provider notice"], "accounts": []})),
}


def _closed_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class SimpleFinFailureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def _sync(self, url):
        cred = Credential("simplefin", url)
        return sync_feed(SimpleFinAdapter(allow_local_http=True), cred,
                         Consent("simplefin", "synthetic-owner", "read-transactions"), {}, since="2026-01-01")

    def _fail(self, route, expected_type):
        url = f"http://{USER}:{SECRET}@127.0.0.1:{self.port}/{route}/simplefin"
        with self.assertRaises(expected_type) as ctx:
            self._sync(url)
        self.assertNotIn(SECRET, str(ctx.exception))
        self.assertIsInstance(ctx.exception, FeedError)
        return str(ctx.exception)

    def test_each_failure_class_has_a_distinct_message(self):
        messages = {
            "network": self._fail_network(),
            "auth": self._fail("auth401", SimpleFinAuthError),
            "auth403": self._fail("auth403", SimpleFinAuthError),
            "rate": self._fail("rate429", SimpleFinRateLimitError),
            "payment": self._fail("payment402", SimpleFinProviderError),
            "server": self._fail("server500", SimpleFinProviderError),
            "malformed": self._fail("notjson", SimpleFinMalformedError),
            "badshape": self._fail("badshape", SimpleFinMalformedError),
            "badtx": self._fail("badtx", SimpleFinMalformedError),
            "provider": self._fail("provider", SimpleFinProviderError),
        }
        # Same class may share wording (401 and 403 are both bad credentials); different classes must differ.
        self.assertIn("rejected", messages["auth403"].lower())
        by_class = {"network": messages["network"], "auth": messages["auth"], "rate": messages["rate"],
                    "malformed": messages["malformed"], "provider": messages["provider"]}
        self.assertEqual(len(set(by_class.values())), len(by_class), by_class)
        self.assertIn("could not reach", messages["network"].lower())
        self.assertIn("rejected", messages["auth"].lower())
        self.assertIn("rate limit", messages["rate"].lower())
        self.assertIn("not valid", messages["malformed"].lower())

    def _fail_network(self):
        url = f"http://{USER}:{SECRET}@127.0.0.1:{_closed_port()}/simplefin"
        with self.assertRaises(SimpleFinNetworkError) as ctx:
            self._sync(url)
        self.assertNotIn(SECRET, str(ctx.exception))
        return str(ctx.exception)

    def test_failures_never_return_lines(self):
        # A refused fetch raises; no partial result is produced for the caller to save.
        for route in ("auth401", "rate429", "notjson"):
            with self.assertRaises(FeedError):
                self._sync(f"http://{USER}:{SECRET}@127.0.0.1:{self.port}/{route}/simplefin")

    def test_provider_notice_is_still_surfaced(self):
        message = self._fail("provider", SimpleFinProviderError)
        self.assertIn("Synthetic provider notice", message)
