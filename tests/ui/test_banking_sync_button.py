import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from PySide6.QtWidgets import QApplication, QLineEdit

from aera import bank_review
from aera.simplefin import SimpleFinAdapter
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])
USER, SECRET = "synthetic-user", "synthetic-secret-ui"
DAY = 1767484800  # 2026-01-04 UTC
PAYLOAD = {"errors": [], "accounts": [{"id": "acct-A", "transactions": [
    {"id": "ui-1", "posted": DAY, "amount": "-3.50", "description": "Synthetic cafe", "pending": False},
    {"id": "ui-2", "posted": DAY, "amount": "20.00", "description": "Synthetic refund", "pending": False}]}]}


class _Fixture(BaseHTTPRequestHandler):
    def do_GET(self):
        route = self.path.strip("/").split("/")[0]
        status, body = {"ok": (200, json.dumps(PAYLOAD)), "auth": (401, "{}"), "rate": (429, "{}")}.get(
            route, (500, "{}"))
        data = body.encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        return


class BankingSyncButtonTests(unittest.TestCase):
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
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)
        self.win.load_demo_company()
        self.win.open_page("banking")
        self.page = self.win.tabs.currentWidget()
        self.page.sync_adapter = SimpleFinAdapter(allow_local_http=True)

    def _url(self, route):
        return f"http://{USER}:{SECRET}@127.0.0.1:{self.port}/{route}/simplefin"

    def _notice(self):
        return self.page.notice.text()

    def test_button_exists_and_sync_shows_counts(self):
        self.assertIn("Sync SimpleFIN...", self.page.buttons)
        self.page.do_sync(self._url("ok"), "a" * 32, "2026-01-01")
        self.assertIn("added 2", self._notice())
        self.assertIn("unmatched now 2", self._notice())
        self.page.do_sync(self._url("ok"), "a" * 32, "2026-01-01")
        self.assertIn("added 0", self._notice())
        self.assertIn("already known 2", self._notice())

    def test_sync_dialog_supplies_the_url_masked_and_not_stored(self):
        with mock.patch.dict(os.environ, {}, clear=False), \
                mock.patch("aera.ui.banking.QInputDialog.getText", return_value=(self._url("ok"), True)) as ask, \
                mock.patch.object(type(self.page), "_choose_bank_account", return_value="a" * 32):
            os.environ.pop("AERA_SIMPLEFIN_ACCESS_URL", None)
            self.page._on_sync()
        self.assertEqual(ask.call_args.args[3], QLineEdit.Password)
        self.assertIn("added", self._notice())
        self.assertNotIn(SECRET, self._notice())

    def test_environment_variable_skips_the_prompt(self):
        with mock.patch.dict(os.environ, {"AERA_SIMPLEFIN_ACCESS_URL": self._url("ok")}), \
                mock.patch("aera.ui.banking.QInputDialog.getText") as ask, \
                mock.patch.object(type(self.page), "_choose_bank_account", return_value="a" * 32):
            self.page._on_sync()
        ask.assert_not_called()
        self.assertIn("added", self._notice())

    def test_each_failure_is_shown_distinctly(self):
        shown = {}
        for route in ("auth", "rate"):
            self.page.do_sync(self._url(route), "a" * 32, "2026-01-01")
            shown[route] = self._notice()
        self.assertIn("rejected", shown["auth"].lower())
        self.assertIn("rate limit", shown["rate"].lower())
        self.assertNotIn(SECRET, shown["auth"] + shown["rate"])
