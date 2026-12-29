"""SimpleFIN credential lifecycle, hardening and acceptance tests (synthetic data only).

All network tests use a local HTTP fixture server. The real-provider acceptance test at the end runs
only when AERA_SIMPLEFIN_ACCESS_URL or AERA_SIMPLEFIN_SETUP_TOKEN is set; otherwise it is skipped.
"""
import base64
import json
import os
import sys
import stat
import tempfile
import threading
import unittest
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal as D
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from aera import bank_review, simplefin_store
from aera.bank_review import BankReviewError
from aera.company import CompanyService
from aera.company_records import load_state
from aera.feeds import Consent, Credential, FeedError, sync_feed
from aera.simplefin import (PlaidFeed, SimpleFinAdapter, SimpleFinAuthError, SimpleFinClaimError,
                            SimpleFinMalformedError, SimpleFinNetworkError, SimpleFinProviderError,
                            SimpleFinRateLimitError, access_url_host, claim_setup_token, sanitize_text,
                            validate_access_url)
from aera.simplefin_store import (SimpleFinCredentialStore, SimpleFinStoreError, connect,
                                  default_store_path, link_access_url, resolve_access_url)
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine

USER, SECRET = "synthetic-user", "synthetic-secret-value"
DAY1 = 1767398400   # 2026-01-03 00:00 UTC
DAY2 = 1767484800   # 2026-01-04 00:00 UTC
BANK_ACCOUNT = "a" * 32

STATE = {"claims": [], "requests": [], "counters": {}}


def _reset_state():
    STATE["claims"] = []
    STATE["requests"] = []
    STATE["counters"] = {}


def _payload_v1():
    return {"errors": [], "accounts": [{
        "id": "acct-A", "name": "Synthetic checking", "currency": "USD", "balance": "0",
        "balance-date": DAY2, "transactions": [
            {"id": "fx-1", "posted": DAY1, "amount": "-12.34", "description": "Synthetic vendor", "pending": False},
            {"id": "fx-2", "posted": DAY2, "amount": "40.00", "description": "Synthetic receipt", "pending": False},
            {"id": "fx-3", "posted": DAY2, "amount": "1.00", "description": "Pending", "pending": True}]}]}


def _payload_v2():
    return {"errlist": [], "connections": [{"conn_id": "CON-1", "name": "Synthetic Bank", "org_id": "ORG-1",
                                            "sfin_url": "https://bank.invalid"}],
            "accounts": [{"id": "acct-V2", "name": "V2 Checking", "conn_id": "CON-1", "currency": "USD",
                          "balance": "10.00", "balance-date": DAY1, "transactions": [
                              {"id": "v2-1", "posted": DAY1, "amount": "-7.25", "description": "V2 Vendor"},
                              {"id": "v2-2", "posted": 0, "amount": "1.00", "description": "V2 Pending",
                               "pending": True}]}]}


class _Handler(BaseHTTPRequestHandler):
    def _send(self, status, body=b"", content_type="application/json", headers=None):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if data:
            self.wfile.write(data)

    def do_GET(self):
        parts = urlsplit(self.path)
        route = parts.path.strip("/").split("/")[0]
        query = parse_qs(parts.query)
        STATE["requests"].append({"method": "GET", "path": parts.path, "query": query,
                                  "auth": self.headers.get("Authorization")})
        count = STATE["counters"].get(route, 0) + 1
        STATE["counters"][route] = count
        port = self.server.server_address[1]
        if route == "ok":
            self._send(200, json.dumps(_payload_v1()))
        elif route == "v2":
            self._send(200, json.dumps(_payload_v2()))
        elif route == "auth":
            self._send(401, "{}")
        elif route == "rate":
            self._send(429, "{}")
        elif route == "always500":
            self._send(500, "{}")
        elif route == "echo":
            self._send(200, json.dumps({"errlist": [{
                "code": "con.auth", "msg": f"Bank login failed with {SECRET}\nplease relink", "conn_id": "CON-1"}],
                "connections": [], "accounts": []}))
        elif route == "errlist_provider":
            self._send(200, json.dumps({"errlist": [{
                "code": "act.failed", "msg": "Failed to read an account\nTry later", "account_id": "acct-A"}],
                "connections": [], "accounts": []}))
        elif route == "flaky429":
            if count == 1:
                self._send(429, "{}", headers={"Retry-After": "2"})
            else:
                self._send(200, json.dumps(_payload_v1()))
        elif route == "flaky429long":
            if count == 1:
                self._send(429, "{}", headers={"Retry-After": "120"})
            else:
                self._send(200, json.dumps(_payload_v1()))
        elif route == "flaky500":
            if count <= 2:
                self._send(500, "{}")
            else:
                self._send(200, json.dumps(_payload_v1()))
        elif route == "dates":
            self._send(200, json.dumps({"errors": [], "accounts": [{"id": "acct-D", "transactions": [
                {"id": "d1", "posted": DAY1 - 1, "amount": "-1.00", "description": "Before midnight"},
                {"id": "d2", "posted": DAY1, "amount": "-2.00", "description": "At midnight"},
                {"id": "d3", "posted": DAY1, "amount": "3.00", "description": "Same day two"},
                {"id": "p1", "pending": True, "posted": 0, "amount": "9.99", "description": "Pending zero"},
                {"id": "p2", "pending": True, "amount": "1.00", "description": "Pending no date"}]}]}))
        elif route == "collision":
            self._send(200, json.dumps({"errors": [], "accounts": [
                {"id": "acct-A", "transactions": [
                    {"id": "same-1", "posted": DAY1, "amount": "-1.00", "description": "A one"},
                    {"id": "unique-1", "posted": DAY1, "amount": "3.00", "description": "A unique"}]},
                {"id": "acct-B", "transactions": [
                    {"id": "same-1", "posted": DAY1, "amount": "-2.00", "description": "B one"},
                    {"id": "other-1", "posted": DAY1, "amount": "4.00", "description": "B other"}]}]}))
        elif route == "sameaccountdup":
            self._send(200, json.dumps({"errors": [], "accounts": [{"id": "acct-A", "transactions": [
                {"id": "dup", "posted": DAY1, "amount": "1.00", "description": "One"},
                {"id": "dup", "posted": DAY1, "amount": "2.00", "description": "Two"}]}]}))
        elif route == "nan":
            self._send(200, json.dumps({"errors": [], "accounts": [{"id": "acct-A", "transactions": [
                {"id": "bad", "posted": DAY1, "amount": "NaN", "description": "Bad amount"}]}]}))
        elif route == "floatdate":
            self._send(200, json.dumps({"errors": [], "accounts": [{"id": "acct-A", "transactions": [
                {"id": "bad", "posted": DAY1 + 0.5, "amount": "1.00", "description": "Bad date"}]}]}))
        elif route == "xredirect":
            self._send(302, "", headers={"Location": "http://example.invalid/steal"})
        elif route == "samehost":
            self._send(302, "", headers={"Location": f"http://127.0.0.1:{port}/ok/simplefin/accounts?version=2"})
        elif route == "windows":
            start = int(query["start-date"][0])
            end = int(query["end-date"][0])
            self._send(200, json.dumps({"errors": [], "accounts": [{"id": "acct-W", "transactions": [
                {"id": f"w-{start}-{end}", "posted": start, "amount": "1.00", "description": "Window"},
                {"id": "common-1", "posted": DAY1, "amount": "2.00", "description": "Same across windows"}]}]}))
        else:
            self._send(500, "{}")

    def do_POST(self):
        length = self.headers.get("Content-Length")
        body = self.rfile.read(int(length or 0))
        parts = urlsplit(self.path)
        code = parts.path.strip("/").split("/")[-1]
        STATE["claims"].append({"method": "POST", "path": parts.path, "content_length": length, "body": body})
        port = self.server.server_address[1]
        access = f"http://{USER}:{SECRET}@127.0.0.1:{port}"
        if code == "good":
            self._send(200, access + "/ok/simplefin\n", "text/plain")
        elif code == "v2good":
            self._send(200, access + "/v2/simplefin", "text/plain")
        elif code == "used":
            self._send(403, "{}")
        elif code == "busy":
            self._send(429, "{}")
        elif code == "boom":
            self._send(500, "{}")
        elif code == "badurl":
            self._send(200, f"http://127.0.0.1:{port}/ok/simplefin", "text/plain")
        elif code == "html":
            self._send(200, "<html>not an access URL</html>", "text/html")
        elif code == "redirect":
            self._send(302, "", "text/plain", {"Location": access + "/ok/simplefin"})
        else:
            self._send(404, "")

    def log_message(self, *args):
        return


class LocalServerCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        _reset_state()

    def url(self, route):
        return f"http://{USER}:{SECRET}@127.0.0.1:{self.port}/{route}/simplefin"

    def claim_url(self, code):
        return f"http://127.0.0.1:{self.port}/claim/{code}"

    def token_for(self, code):
        return base64.b64encode(self.claim_url(code).encode("utf-8")).decode("ascii")

    def adapter(self, **kwargs):
        sleeps = kwargs.pop("sleeps", [])
        kwargs.setdefault("allow_local_http", True)
        return SimpleFinAdapter(sleep=sleeps.append, **kwargs), sleeps

    def get_requests(self, route):
        return [r for r in STATE["requests"] if r["path"].strip("/").split("/")[0] == route]


@contextmanager
def clean_env(**values):
    with mock.patch.dict(os.environ, values, clear=False):
        for key in ("AERA_SIMPLEFIN_ACCESS_URL", "AERA_SIMPLEFIN_STORE", "AERA_SIMPLEFIN_SETUP_TOKEN"):
            if key not in values:
                os.environ.pop(key, None)
        yield


class ClaimTests(LocalServerCase):
    def test_claim_posts_empty_once_and_returns_access_url(self):
        adapter, sleeps = self.adapter()
        token = self.token_for("good")
        url = adapter.claim(token)
        self.assertEqual(url, f"http://{USER}:{SECRET}@127.0.0.1:{self.port}/ok/simplefin")
        self.assertEqual(len(STATE["claims"]), 1)
        claim = STATE["claims"][0]
        self.assertEqual((claim["method"], claim["path"], claim["content_length"], claim["body"]),
                         ("POST", "/claim/good", "0", b""))
        self.assertEqual(sleeps, [])
        self.assertNotIn(SECRET, repr(adapter))
        self.assertEqual(claim_setup_token(token, adapter=adapter), url)

    def test_claim_accepts_wrapped_base64_without_padding(self):
        adapter, _ = self.adapter()
        token = self.token_for("good").rstrip("=")
        wrapped = " \n".join(token[i:i + 20] for i in range(0, len(token), 20)) + "\n"
        self.assertTrue(adapter.claim(wrapped).endswith("/ok/simplefin"))

    def test_claim_rejects_bad_base64_and_non_url_without_a_request(self):
        adapter, _ = self.adapter()
        for raw in ("", "   ", "not base64!!!", base64.b64encode(b"hello").decode()):
            with self.subTest(raw=raw):
                with self.assertRaises(SimpleFinClaimError):
                    adapter.claim(raw)
        self.assertEqual(STATE["claims"], [])

    def test_claim_refuses_plain_http_outside_loopback(self):
        adapter, _ = self.adapter(allow_local_http=False)
        token = base64.b64encode(b"http://bridge.example.invalid/simplefin/claim/x").decode()
        with self.assertRaises(SimpleFinClaimError) as ctx:
            adapter.claim(token)
        self.assertIn("https claim URL", str(ctx.exception))
        self.assertEqual(STATE["claims"], [])

    def test_claim_403_warns_token_may_be_compromised_and_is_not_retried(self):
        adapter, sleeps = self.adapter()
        with self.assertRaises(SimpleFinClaimError) as ctx:
            adapter.claim(self.token_for("used"))
        message = str(ctx.exception).lower()
        self.assertIn("compromised", message)
        self.assertIn("disable", message)
        self.assertNotIn(SECRET, str(ctx.exception))
        self.assertEqual(len(STATE["claims"]), 1)
        self.assertEqual(sleeps, [])

    def test_claim_429_and_500_are_not_retried(self):
        adapter, sleeps = self.adapter()
        with self.assertRaises(SimpleFinRateLimitError):
            adapter.claim(self.token_for("busy"))
        with self.assertRaises(SimpleFinProviderError):
            adapter.claim(self.token_for("boom"))
        self.assertEqual(len(STATE["claims"]), 2)
        self.assertEqual(sleeps, [])

    def test_claim_rejects_an_invalid_access_url_answer(self):
        adapter, _ = self.adapter()
        for code in ("badurl", "html"):
            with self.subTest(code=code):
                with self.assertRaises(SimpleFinMalformedError) as ctx:
                    adapter.claim(self.token_for(code))
                self.assertNotIn(SECRET, str(ctx.exception))

    def test_claim_redirect_is_refused(self):
        adapter, _ = self.adapter()
        with self.assertRaises(SimpleFinProviderError) as ctx:
            adapter.claim(self.token_for("redirect"))
        self.assertIn("redirected", str(ctx.exception).lower())
        self.assertEqual(len(STATE["claims"]), 1)

    def test_claim_network_failure_warns_token_may_be_used(self):
        import socket
        adapter, _ = self.adapter()
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        token = base64.b64encode(f"http://127.0.0.1:{port}/claim/good".encode()).decode()
        with self.assertRaises(SimpleFinNetworkError) as ctx:
            adapter.claim(token)
        self.assertIn("may be used", str(ctx.exception).lower())
        self.assertNotIn(SECRET, str(ctx.exception))


class CredentialStoreTests(LocalServerCase):
    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.path = self.base / "private" / "simplefin.json"
        self.store = SimpleFinCredentialStore(self.path, environ={}, allow_local_http=True)
        self.access_url = f"https://{USER}:{SECRET}@bridge.example.invalid/simplefin"

    def test_save_load_status_and_owner_only_permissions(self):
        self.assertEqual(self.store.status()["connected"], False)
        status = self.store.save(self.access_url)
        self.assertEqual({k: status[k] for k in ("connected", "source", "host", "needs_relink", "error")},
                         {"connected": True, "source": "store", "host": "bridge.example.invalid",
                          "needs_relink": False, "error": None})
        self.assertNotIn(SECRET, repr(status))
        self.assertNotIn("synthetic-user", repr(status))
        self.assertEqual(self.store.load().reveal(), self.access_url)
        self.assertNotIn(SECRET, repr(self.store.load()))
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(os.stat(self.path.parent).st_mode), 0o700)
        self.assertEqual(self.store.path, self.path)

    def test_file_readable_by_others_is_refused(self):
        if os.name != "posix":
            self.skipTest("POSIX file permissions test")
        self.store.save(self.access_url)
        os.chmod(self.path, 0o644)
        with self.assertRaises(SimpleFinStoreError) as ctx:
            self.store.load()
        self.assertIn("permissions", str(ctx.exception).lower())
        self.assertNotIn(SECRET, str(ctx.exception))
        status = self.store.status()
        self.assertFalse(status["connected"])
        self.assertIn("permissions", status["error"].lower())
        os.chmod(self.path, 0o600)
        self.assertEqual(self.store.load().reveal(), self.access_url)
        os.chmod(self.path, 0o644)
        self.assertTrue(self.store.revoke())  # revoking must still work when permissions were opened
        self.assertFalse(self.path.exists())

    def test_damaged_file_is_refused_safely(self):
        self.path.parent.mkdir(mode=0o700, parents=True)
        self.path.write_text("{not json", encoding="utf-8")
        if os.name == "posix":
            os.chmod(self.path, 0o600)
        with self.assertRaises(SimpleFinStoreError) as ctx:
            self.store.load()
        self.assertIn("damaged", str(ctx.exception).lower())
        self.assertNotIn(SECRET, str(ctx.exception))
        self.assertFalse(self.store.status()["connected"])
        self.assertIn("damaged", self.store.status()["error"].lower())

    def test_revoke_removes_the_credential(self):
        self.store.save(self.access_url)
        self.assertTrue(self.store.revoke())
        self.assertFalse(self.path.exists())
        self.assertFalse(self.store.revoke())
        self.assertFalse(self.store.status()["connected"])
        self.assertIsNone(self.store.load())

    def test_needs_relink_mark_is_redacted_and_can_be_cleared(self):
        self.store.save(self.access_url)
        self.store.mark_needs_relink(f"Rejected {self.access_url}\nfor {USER}:{SECRET}")
        record = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertTrue(record["needs_relink"])
        self.assertNotIn(SECRET, record["last_error"])
        self.assertNotIn(self.access_url, record["last_error"])
        self.assertNotIn("\n", record["last_error"])
        status = self.store.status()
        self.assertTrue(status["connected"])
        self.assertTrue(status["needs_relink"])
        self.assertNotIn(SECRET, json.dumps(status))
        self.store.mark_ok()
        self.assertFalse(self.store.status()["needs_relink"])
        self.assertIsNone(self.store.status()["error"])

    def test_environment_override_takes_precedence(self):
        env_url = f"https://{USER}:{SECRET}@override.example.invalid/simplefin"
        env_store = SimpleFinCredentialStore(self.path, environ={"AERA_SIMPLEFIN_ACCESS_URL": env_url},
                                             allow_local_http=True)
        status = env_store.status()
        self.assertEqual((status["connected"], status["source"], status["host"]),
                         (True, "environment", "override.example.invalid"))
        self.assertEqual(resolve_access_url({"AERA_SIMPLEFIN_ACCESS_URL": env_url}, self.store),
                         (env_url, "environment"))
        self.assertEqual(resolve_access_url({}, self.store), (None, None))
        self.store.save(self.access_url)
        self.assertEqual(resolve_access_url({}, self.store), (self.access_url, "store"))
        bad = SimpleFinCredentialStore(self.path, environ={"AERA_SIMPLEFIN_ACCESS_URL": "http://bad.invalid"},
                                       allow_local_http=True)
        self.assertFalse(bad.status()["connected"])
        self.assertIn("not valid", bad.status()["error"].lower())

    def test_store_path_override_and_platform_default(self):
        self.assertEqual(default_store_path({"AERA_SIMPLEFIN_STORE": "/tmp/synthetic-sf.json"}),
                         Path("/tmp/synthetic-sf.json"))
        # The platform default: APPDATA on Windows, Application Support on macOS, XDG elsewhere.
        env = {"XDG_DATA_HOME": "/tmp/synthetic-xdg", "APPDATA": "/tmp/synthetic-appdata"}
        if os.name == "nt":
            expected = Path("/tmp/synthetic-appdata/Aera/simplefin.json")
        elif sys.platform == "darwin":
            expected = Path.home() / "Library" / "Application Support" / "Aera" / "simplefin.json"
        else:
            expected = Path("/tmp/synthetic-xdg/aera/simplefin.json")
        self.assertEqual(default_store_path(env), expected)
        self.assertEqual(SimpleFinCredentialStore(path=None, environ={"AERA_SIMPLEFIN_STORE": "/tmp/x"}).path,
                         Path("/tmp/x"))

    def test_link_access_url_validates_and_saves(self):
        for bad in ("http://user:secret@bridge.example.invalid/simplefin", self.access_url + "?x=1",
                    "https://bridge.example.invalid/simplefin", " ", None):
            with self.subTest(bad=bad):
                with self.assertRaises(FeedError):
                    link_access_url(self.store, bad)
        self.assertFalse(self.store.status()["connected"])
        status = link_access_url(self.store, self.access_url)
        self.assertEqual((status["connected"], status["source"]), (True, "store"))
        self.assertEqual(self.store.load().reveal(), self.access_url)

    def test_connect_claims_a_token_and_saves_only_in_the_machine_store(self):
        adapter, _ = self.adapter()
        status = connect(self.store, self.token_for("good"), adapter=adapter)
        self.assertEqual((status["connected"], status["source"], status["host"], status["needs_relink"]),
                         (True, "store", f"127.0.0.1:{self.port}", False))
        self.assertEqual(self.store.load().reveal(), self.url("ok"))
        self.assertNotIn(SECRET, repr(status))
        raw = self.path.read_bytes()
        self.assertIn(b"access_url", raw)
        self.assertEqual(len(STATE["claims"]), 1)


class SyncLifecycleCase(LocalServerCase):
    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.company_dir = self.base / "company"
        self.company_dir.mkdir()
        self.path = self.company_dir / "Live sync.aera"
        CompanyService(DemoEngine()).create(self.path, name="Synthetic live sync")
        self.store = CompanyStore(self.path)
        self.cred_path = self.base / "machine" / "simplefin.json"
        self.creds = SimpleFinCredentialStore(self.cred_path, environ={}, allow_local_http=True)

    def connect_store(self, code="good"):
        adapter, _ = self.adapter()
        return connect(self.creds, self.token_for(code), adapter=adapter)

    def link(self, route):
        return link_access_url(self.creds, self.url(route))

    def sync(self, *, access_url=None, adapter=None, env=None, bank_account_id=BANK_ACCOUNT):
        adapter = adapter or self.adapter()[0]
        with clean_env(**(env or {})):
            return bank_review.sync_simplefin(self.store, access_url=access_url, bank_account_id=bank_account_id,
                                              since="2026-01-01", granted_by="synthetic-owner", adapter=adapter,
                                              credential_store=self.creds)

    def company_raw(self):
        return self.path.read_bytes() + b"".join(
            p.read_bytes() for p in self.company_dir.glob("*.aera*") if p.is_file() and p != self.path)

    def assert_no_secret(self):
        raw = self.company_raw()
        self.assertNotIn(SECRET.encode(), raw)
        self.assertNotIn(USER.encode(), raw)


class SyncLifecycleTests(SyncLifecycleCase):
    def test_saved_credential_syncs_without_an_explicit_url(self):
        self.connect_store()
        counts = self.sync()
        self.assertEqual((counts["added"], counts["duplicates"], counts["unmatched"]), (2, 0, 2))
        status = bank_review.simplefin_connection_status(self.store, credential_store=self.creds)
        self.assertEqual((status["credential"]["connected"], status["credential"]["source"]), (True, "store"))
        last = status["last_sync"]
        self.assertTrue(last["ok"])
        self.assertIsNone(last["error"])
        self.assertEqual((last["last_success"]["added"], last["last_success"]["duplicates"], last["since"]),
                         (2, 0, "2026-01-01"))
        self.assertEqual((last["bank_account_id"], last["last_success_at"]), (BANK_ACCOUNT, last["last_attempt_at"]))
        self.assertEqual(last["last_success"]["added"], 2)
        self.assert_no_secret()
        self.assertIn(b"fx-1", self.path.read_bytes())  # sanity: the company file is the right file

    def test_repeat_sync_adds_nothing_and_updates_last_sync(self):
        self.connect_store()
        first = self.sync()
        self.assertTrue(bank_review.simplefin_last_sync(self.store)["ok"])
        second = self.sync()
        self.assertEqual((second["added"], second["duplicates"]), (0, 2))
        self.assertEqual(len(bank_review.read_book(self.store).lines), 2)
        last = bank_review.simplefin_last_sync(self.store)
        self.assertEqual((last["ok"], last["last_success"]["added"], last["last_success"]["duplicates"]),
                         (True, 0, 2))
        self.assertEqual(last["last_success"], {"fetched": 2, "added": 0, "duplicates": 2,
                                               "changed_needs_review": 0, "unmatched": 2})
        self.assert_no_secret()

    def test_auth_failure_keeps_state_marks_relink_and_success_clears_it(self):
        self.connect_store()
        self.sync()
        before = bank_review.read_book(self.store).digest()
        success_before = bank_review.simplefin_last_sync(self.store)["last_success"]
        self.link("auth")
        with self.assertRaises(BankReviewError) as ctx:
            self.sync()
        message = str(ctx.exception).lower()
        self.assertIn("rejected", message)
        self.assertIn("re-link", message)
        self.assertNotIn(SECRET, str(ctx.exception))
        self.assertEqual(bank_review.read_book(self.store).digest(), before)
        last = bank_review.simplefin_last_sync(self.store)
        self.assertFalse(last["ok"])
        self.assertEqual(last["last_success"], success_before)
        self.assertIn("rejected", last["error"].lower())
        self.assertNotIn(SECRET, last["error"])
        self.assertIsNotNone(last["last_success_at"])
        credential = self.creds.status()
        self.assertTrue(credential["needs_relink"])
        self.assertIn("rejected", credential["error"].lower())
        self.assertNotIn(SECRET, json.dumps(self.creds.status()))
        self.assert_no_secret()
        self.link("ok")
        self.assertEqual(self.sync()["added"], 0)
        self.assertFalse(self.creds.status()["needs_relink"])
        self.assertIsNone(self.creds.status()["error"])
        self.assertTrue(bank_review.simplefin_last_sync(self.store)["ok"])
        self.assertEqual(bank_review.read_book(self.store).digest(), before)

    def test_network_failure_keeps_reviewed_state_and_last_success(self):
        self.connect_store()
        self.sync()
        bank_review.categorise(self.store, "fx-1", "expense-synthetic", {"expense-synthetic"})
        before = bank_review.read_book(self.store).digest()
        known_before = dict(load_state(self.store)["feeds"]["known"])
        success_before = bank_review.simplefin_last_sync(self.store)["last_success"]
        self.link("rate")
        adapter, sleeps = self.adapter()
        with self.assertRaises(BankReviewError) as ctx:
            self.sync(adapter=adapter)
        self.assertIn("rate limit", str(ctx.exception).lower())
        self.assertEqual(sleeps, [0.25, 0.5])  # bounded retries, no real wait in the test
        self.assertEqual(bank_review.read_book(self.store).digest(), before)
        self.assertEqual(bank_review.read_book(self.store).line("fx-1").status, "categorised")
        self.assertEqual(load_state(self.store)["feeds"]["known"], known_before)
        last = bank_review.simplefin_last_sync(self.store)
        self.assertFalse(last["ok"])
        self.assertEqual(last["last_success"], success_before)
        self.assertIn("rate limit", last["error"].lower())
        self.assertFalse(self.creds.status()["needs_relink"])  # only auth failures need a re-link
        self.assert_no_secret()

    def test_interrupted_first_sync_saves_no_lines_but_records_error(self):
        self.link("always500")
        adapter, sleeps = self.adapter()
        with self.assertRaises(BankReviewError):
            self.sync(adapter=adapter)
        self.assertIsNone(bank_review.read_book(self.store))
        self.assertEqual(sleeps, [0.25, 0.5])
        last = bank_review.simplefin_last_sync(self.store)
        self.assertFalse(last["ok"])
        self.assertIsNone(last["last_success"])
        self.assertIsNone(last["last_success_at"])
        self.assertIn("500", last["error"])
        self.assert_no_secret()

    def test_explicit_access_url_does_not_touch_the_machine_store(self):
        counts = self.sync(access_url=self.url("ok"))
        self.assertEqual(counts["added"], 2)
        self.assertFalse(self.creds.path.exists())
        self.assertFalse(self.creds.status()["connected"])
        self.assertTrue(bank_review.simplefin_last_sync(self.store)["ok"])
        self.assert_no_secret()

    def test_environment_overrides_a_saved_credential(self):
        self.link("auth")
        counts = self.sync(env={"AERA_SIMPLEFIN_ACCESS_URL": self.url("ok")})
        self.assertEqual(counts["added"], 2)
        self.assertTrue(bank_review.simplefin_last_sync(self.store)["ok"])
        self.assertFalse(self.creds.status()["needs_relink"])
        env_store = SimpleFinCredentialStore(self.cred_path, environ={"AERA_SIMPLEFIN_ACCESS_URL": self.url("ok")},
                                             allow_local_http=True)
        self.assertEqual(env_store.status()["source"], "environment")
        self.assertEqual(env_store.status()["host"], f"127.0.0.1:{self.port}")

    def test_no_url_anywhere_refuses_without_writing(self):
        with self.assertRaises(BankReviewError) as ctx:
            self.sync()
        self.assertIn("no simplefin access url", str(ctx.exception).lower())
        self.assertIsNone(bank_review.read_book(self.store))
        self.assertIsNone(bank_review.simplefin_last_sync(self.store))
        self.assertNotIn("feeds", load_state(self.store))

    def test_damaged_or_unsafe_credential_file_blocks_sync_safely(self):
        self.creds.path.parent.mkdir(mode=0o700, parents=True)
        self.creds.path.write_text("{damaged", encoding="utf-8")
        if os.name == "posix":
            os.chmod(self.creds.path, 0o600)
        with self.assertRaises(BankReviewError) as ctx:
            self.sync()
        message = str(ctx.exception).lower()
        self.assertIn("damaged", message)
        self.assertIn("nothing was synced", message)
        self.assertIsNone(bank_review.read_book(self.store))

    def test_errlist_auth_failure_message_is_sanitized_in_company_status(self):
        with self.assertRaises(BankReviewError) as ctx:
            self.sync(access_url=self.url("echo"))
        self.assertIn("re-link", str(ctx.exception).lower())
        self.assertNotIn(SECRET, str(ctx.exception))
        last = bank_review.simplefin_last_sync(self.store)
        self.assertFalse(last["ok"])
        self.assertIn("con.auth", last["error"])
        self.assertNotIn(SECRET, last["error"])
        self.assertNotIn("\n", last["error"])
        self.assert_no_secret()

    def test_existing_public_helpers_keep_their_signatures_and_messages(self):
        self.assertEqual(bank_review.access_url_from_environment(
            {"AERA_SIMPLEFIN_ACCESS_URL": "https://u:p@h/x"}), "https://u:p@h/x")
        self.assertIsNone(bank_review.access_url_from_environment({}))
        with self.assertRaises(BankReviewError) as ctx:
            self.sync(access_url="")
        self.assertTrue(str(ctx.exception).startswith("No SimpleFIN access URL was given"))


class ProtocolAndRetryTests(LocalServerCase):
    def fetch(self, route, *, since="2026-01-01", until=None, **kwargs):
        adapter, sleeps = self.adapter(**kwargs)
        result = adapter.fetch(Credential("simplefin", self.url(route)), since, until)
        return result, sleeps

    def test_retry_after_is_honored_then_request_succeeds(self):
        result, sleeps = self.fetch("flaky429")
        self.assertEqual([t.provider_id for t in result], ["fx-1", "fx-2"])
        self.assertEqual(sleeps, [2.0])
        self.assertEqual(len(self.get_requests("flaky429")), 2)

    def test_retry_after_is_capped_at_thirty_seconds(self):
        result, sleeps = self.fetch("flaky429long")
        self.assertEqual(len(result), 2)
        self.assertEqual(sleeps, [30.0])

    def test_5xx_retries_use_exponential_backoff(self):
        result, sleeps = self.fetch("flaky500")
        self.assertEqual(len(result), 2)
        self.assertEqual(sleeps, [0.25, 0.5])
        self.assertEqual(len(self.get_requests("flaky500")), 3)

    def test_exhausted_server_and_rate_limit_errors_are_distinct(self):
        with self.assertRaises(SimpleFinProviderError) as server:
            self.fetch("always500")
        with self.assertRaises(SimpleFinRateLimitError) as rate:
            self.fetch("rate")
        self.assertNotEqual(str(server.exception), str(rate.exception))
        self.assertIn("500", str(server.exception))
        self.assertIn("rate limit", str(rate.exception).lower())

    def test_auth_failure_is_not_retried(self):
        with self.assertRaises(SimpleFinAuthError) as ctx:
            self.fetch("auth")
        self.assertEqual(len(self.get_requests("auth")), 1)
        self.assertIn("re-link", str(ctx.exception).lower())

    def test_v2_request_uses_version_two_and_accepts_v2_shape(self):
        result, _ = self.fetch("v2")
        self.assertEqual([(t.provider_id, str(t.amount), t.date) for t in result],
                         [("v2-1", "-7.25", "2026-01-03")])
        request = self.get_requests("v2")[0]
        self.assertEqual(request["query"].get("version"), ["2"])
        self.assertIn("start-date", request["query"])
        self.assertNotIn("end-date", request["query"])
        self.assertTrue(request["auth"].startswith("Basic "))

    def test_v2_errlist_auth_error_is_redacted_and_sanitized(self):
        with self.assertRaises(SimpleFinAuthError) as ctx:
            self.fetch("echo")
        message = str(ctx.exception)
        self.assertNotIn(SECRET, message)
        self.assertNotIn("\n", message)
        self.assertIn("con.auth", message)
        self.assertIn("Re-link", message)

    def test_v2_errlist_provider_error_is_shown(self):
        with self.assertRaises(SimpleFinProviderError) as ctx:
            self.fetch("errlist_provider")
        message = str(ctx.exception)
        self.assertIn("act.failed", message)
        self.assertIn("Failed to read an account", message)
        self.assertNotIn("\n", message)

    def test_dates_are_utc_and_pending_items_are_skipped(self):
        result, _ = self.fetch("dates", since="2026-01-01")
        self.assertEqual([(t.provider_id, t.date) for t in result],
                         [("d1", "2026-01-02"), ("d2", "2026-01-03"), ("d3", "2026-01-03")])
        self.assertNotIn("p1", [t.provider_id for t in result])
        self.assertNotIn("p2", [t.provider_id for t in result])

    def test_transaction_ids_shared_by_two_accounts_are_prefixed(self):
        result, _ = self.fetch("collision")
        by_id = {t.provider_id: t for t in result}
        self.assertEqual(set(by_id), {"acct-A:same-1", "acct-B:same-1", "unique-1", "other-1"})
        self.assertEqual(str(by_id["acct-A:same-1"].amount), "-1.00")
        self.assertEqual(str(by_id["acct-B:same-1"].amount), "-2.00")

    def test_duplicate_id_in_one_account_is_refused(self):
        with self.assertRaises(SimpleFinMalformedError) as ctx:
            self.fetch("sameaccountdup")
        self.assertIn("duplicate transaction id", str(ctx.exception).lower())

    def test_non_finite_amounts_and_non_integer_dates_are_refused(self):
        with self.assertRaises(SimpleFinMalformedError):
            self.fetch("nan")
        with self.assertRaises(SimpleFinMalformedError):
            self.fetch("floatdate")

    def test_until_splits_into_max_90_day_windows_and_dedupes_across_windows(self):
        result, sleeps = self.fetch("windows", since="2026-01-01", until="2026-07-01")
        ids = [t.provider_id for t in result]
        self.assertEqual(len(ids), 4)
        self.assertEqual(ids.count("common-1"), 1)
        requests = self.get_requests("windows")
        self.assertEqual(len(requests), 3)
        self.assertEqual(sleeps, [])
        previous_end = None
        for index, request in enumerate(requests):
            start = int(request["query"]["start-date"][0])
            end = int(request["query"]["end-date"][0])
            self.assertLessEqual(end - start, 90 * 86400)
            self.assertEqual(request["query"].get("version"), ["2"])
            if previous_end is not None:
                self.assertEqual(start, previous_end)
            previous_end = end
        self.assertEqual(previous_end, int(datetime(2026, 7, 1, tzinfo=timezone.utc).timestamp()))
        expected = {f"w-{int(r['query']['start-date'][0])}-{int(r['query']['end-date'][0])}" for r in requests}
        self.assertEqual({provider_id for provider_id in ids if provider_id != "common-1"}, expected)

    def test_sync_feed_forwards_until_when_given(self):
        class Adapter:
            def __init__(self):
                self.calls = []

            def fetch(self, credential, since, until=None):
                self.calls.append((since, until))
                return ()

        adapter = Adapter()
        consent = Consent("simplefin", "owner", "read-transactions")
        sync_feed(adapter, Credential("simplefin", "x"), consent, {}, "2026-01-01", until="2026-07-01")
        self.assertEqual(adapter.calls, [("2026-01-01", "2026-07-01")])

    def test_invalid_dates_and_unsafe_urls_are_refused_before_network(self):
        adapter, _ = self.adapter()
        credential = Credential("simplefin", self.url("ok"))
        for kwargs in ({"since": "not-a-date"}, {"since": "2026-02-01", "until": "2026-01-01"}):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(FeedError):
                    adapter.fetch(credential, kwargs["since"], kwargs.get("until"))
        self.assertEqual(STATE["requests"], [])
        for bad in ("http://u:p@example.invalid/x", "https://bridge.invalid/x", "https://u:p@bridge.invalid/x?q=1",
                    "https://u:p@bridge.invalid:bad/x", "https://u:p@bridge.invalid/x#frag"):
            with self.subTest(bad=bad):
                with self.assertRaises(FeedError):
                    validate_access_url(bad)
        self.assertEqual(access_url_host(self.url("ok"), allow_local_http=True), f"127.0.0.1:{self.port}")
        strict, _ = self.adapter(allow_local_http=False)
        with self.assertRaises(FeedError) as ctx:
            strict.fetch(Credential("simplefin", f"http://{USER}:{SECRET}@example.invalid/simplefin"),
                         "2026-01-01")
        self.assertIn("must use https", str(ctx.exception))

    def test_cross_host_redirect_is_refused(self):
        with self.assertRaises(SimpleFinProviderError) as ctx:
            self.fetch("xredirect")
        self.assertIn("redirected", str(ctx.exception).lower())
        self.assertEqual(len(self.get_requests("xredirect")), 1)

    def test_same_host_redirect_is_followed_with_the_auth_header(self):
        result, _ = self.fetch("samehost")
        self.assertEqual([t.provider_id for t in result], ["fx-1", "fx-2"])
        requests = STATE["requests"]
        self.assertEqual(len(requests), 2)
        self.assertTrue(all(r["auth"] and r["auth"].startswith("Basic ") for r in requests))
        self.assertEqual(requests[1]["path"], "/ok/simplefin/accounts")

    def test_sanitize_text_redacts_urls_control_characters_and_limits_length(self):
        cleaned = sanitize_text("bad https://user:topsecret@host/x\nline\x00" + "x" * 1000, limit=80)
        self.assertNotIn("topsecret", cleaned)
        self.assertNotIn("\n", cleaned)
        self.assertNotIn("\x00", cleaned)
        self.assertIn("https://[hidden]@host/x", cleaned)
        self.assertLessEqual(len(cleaned), 80)

    def test_plaid_still_fails_closed(self):
        with self.assertRaises(NotImplementedError):
            PlaidFeed().fetch(Credential("plaid", "synthetic"), "2026-01-01")


_LIVE_URL = os.environ.get("AERA_SIMPLEFIN_ACCESS_URL", "").strip()
_LIVE_TOKEN = os.environ.get("AERA_SIMPLEFIN_SETUP_TOKEN", "").strip()


@unittest.skipUnless(_LIVE_URL or _LIVE_TOKEN,
                     "live SimpleFIN acceptance was not run: set AERA_SIMPLEFIN_ACCESS_URL or "
                     "AERA_SIMPLEFIN_SETUP_TOKEN and run this test again")
class LiveSimpleFinAcceptanceTests(unittest.TestCase):
    """Real-provider check: claim (when a setup token is given), authenticate and parse /accounts.

    This is read-only and never touches a company file. It is skipped unless a real credential is set.
    """

    def test_live_claim_or_fetch_returns_parseable_transactions(self):
        adapter = SimpleFinAdapter()
        if _LIVE_TOKEN and not _LIVE_URL:
            access_url = adapter.claim(_LIVE_TOKEN)
        else:
            access_url = _LIVE_URL
        since = datetime.now(timezone.utc).date().replace(day=1).isoformat()
        transactions = adapter.fetch(Credential("simplefin", access_url), since)
        self.assertIsInstance(transactions, tuple)
        for transaction in transactions:
            self.assertRegex(transaction.date, r"^\d{4}-\d{2}-\d{2}$")
            self.assertTrue(transaction.amount.is_finite())


if __name__ == "__main__":
    unittest.main()
