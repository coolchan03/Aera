"""Banking page: link a SimpleFIN setup token, keep the credential outside the company file, sync with it."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import base64
import json
import stat
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from PySide6.QtWidgets import QApplication

from aera.simplefin import SimpleFinAdapter
from aera.simplefin_store import SimpleFinCredentialStore
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])
USER, SECRET = "synthetic-user", "synthetic-secret-link-ui"
DAY = 1767484800  # 2026-01-04 UTC
PAYLOAD = {"errors": [], "accounts": [{"id": "acct-L", "transactions": [
    {"id": "link-1", "posted": DAY, "amount": "-3.50", "description": "Synthetic cafe", "pending": False},
    {"id": "link-2", "posted": DAY, "amount": "20.00", "description": "Synthetic refund", "pending": False}]}]}


class _Fixture(BaseHTTPRequestHandler):
    def _send(self, status, body):
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        if self.path.split("?")[0] == "/claim":
            port = self.server.server_address[1]
            route = "auth" if getattr(self.server, "claim_auth", False) else "ok"
            self._send(200, f"http://{USER}:{SECRET}@127.0.0.1:{port}/{route}/simplefin")
        else:
            self._send(404, "{}")

    def do_GET(self):
        route = self.path.strip("/").split("/")[0]
        status, body = {"ok": (200, json.dumps(PAYLOAD)), "auth": (401, "{}"), "rate": (429, "{}")}.get(
            route, (500, "{}"))
        self._send(status, body)

    def log_message(self, *args):
        return


class SimpleFinLinkUiTests(unittest.TestCase):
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
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)
        self.win.load_demo_company()
        self.win.open_page("banking")
        self.page = self.win.tabs.currentWidget()
        self.store = SimpleFinCredentialStore(path=Path(self.folder.name) / "creds" / "simplefin.json",
                                              allow_local_http=True)
        self.page.credential_store = self.store
        self.page.link_adapter = SimpleFinAdapter(allow_local_http=True)
        self.page.sync_adapter = SimpleFinAdapter(allow_local_http=True)
        self.server.claim_auth = False

    def _url(self, route):
        return f"http://{USER}:{SECRET}@127.0.0.1:{self.port}/{route}/simplefin"

    def _token(self):
        return base64.b64encode(f"http://127.0.0.1:{self.port}/claim".encode("ascii")).decode("ascii")

    def test_link_claims_the_token_and_saves_the_credential_outside_the_company_file(self):
        status = self.page.do_link_simplefin(self._token())
        self.assertIsNotNone(status)
        self.assertIs(status["connected"], True)
        self.assertEqual(status["source"], "store")
        self.assertEqual(status["host"], f"127.0.0.1:{self.port}")
        notice = self.page.notice.text()
        self.assertIn("not in the company file", notice)
        self.assertNotIn(SECRET, notice)
        self.assertEqual(self.store.load().reveal(), self._url("ok"))
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(self.store.path.stat().st_mode), 0o600)
        self.assertNotIn(SECRET.encode(), Path(self.page.workspace.path).read_bytes())

        failed = self.page.do_link_simplefin("not-base64!!")
        self.assertIsNone(failed)
        self.assertIn("Not linked:", self.page.notice.text())
        self.assertEqual(self.store.load().reveal(), self._url("ok"))

    def test_saved_credential_sync_runs_without_a_prompt(self):
        self.page.do_link_simplefin(self._token())
        with mock.patch.dict(os.environ, {}, clear=False), \
                mock.patch("aera.ui.banking.QInputDialog.getText") as ask, \
                mock.patch.object(type(self.page), "_choose_bank_account", return_value="a" * 32):
            os.environ.pop("AERA_SIMPLEFIN_ACCESS_URL", None)
            os.environ.pop("AERA_SIMPLEFIN_STORE", None)
            self.page._on_sync()
            self.assertIn("added 2", self.page.notice.text())
            self.page._on_sync()
            self.assertIn("added 0", self.page.notice.text())
            self.assertIn("already known 2", self.page.notice.text())
        ask.assert_not_called()
        self.assertNotIn(SECRET, self.page.notice.text())

    def test_auth_failure_from_the_saved_credential_asks_for_a_re_link(self):
        self.store.save(self._url("auth"))
        with mock.patch.dict(os.environ, {}, clear=False), \
                mock.patch.object(type(self.page), "_choose_bank_account", return_value="a" * 32):
            os.environ.pop("AERA_SIMPLEFIN_ACCESS_URL", None)
            os.environ.pop("AERA_SIMPLEFIN_STORE", None)
            self.page._on_sync()
        self.assertIn("rejected", self.page.notice.text().lower())
        self.assertNotIn(SECRET, self.page.notice.text())
        status = self.store.status()
        self.assertIs(status["needs_relink"], True)
        self.assertNotIn(SECRET, status["error"] or "")


if __name__ == "__main__":
    unittest.main()
