"""Web SimpleFIN credential lifecycle: link, status, revoke and saved-credential sync resolution. Synthetic only."""
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from aera import security
from aera.company import CompanyService
from aera.storage import CompanyStore
from tests.test_company import WorkflowOnlyEngine
from tests.test_web import WebApiTests

SECRET = "synthetic-web-simplefin-secret"


class WebSimpleFinTests(WebApiTests):
    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory(prefix="aera-sfin-web-", dir=Path(__file__).resolve().parents[1] / ".runtime")
        self.addCleanup(folder.cleanup)
        self.store_path = Path(folder.name) / "creds" / "simplefin.json"
        patcher = mock.patch.dict(os.environ, {"AERA_SIMPLEFIN_STORE": str(self.store_path)})
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("AERA_SIMPLEFIN_ACCESS_URL", None)
        self.admin = self.login("admin", "synthetic-admin-pass")
        self.viewer = self.login("viewer", "synthetic-user-pass")
        self.good_url = f"https://synthetic-user:{SECRET}@bridge.example/simplefin"

    def test_simplefin_routes_need_a_session_and_own_company(self):
        path = str(self.path)
        self.assertEqual(self.call("GET", "/api/banking/simplefin?path=" + path)[0], 401)
        self.assertEqual(self.call("POST", "/api/banking/simplefin/connect", {"path": path})[0], 401)
        self.assertEqual(self.call("POST", "/api/banking/simplefin/revoke", {"path": path})[0], 401)
        other = Path(self.folder.name) / "Other.aera"
        CompanyService(WorkflowOnlyEngine()).create(other, name="Synthetic other")
        status, data = self.call("POST", "/api/banking/simplefin/connect",
                                 {"path": str(other), "access_url": self.good_url}, token=self.admin)
        self.assertEqual(status, 403, data)
        self.assertNotIn(SECRET, json.dumps(data))
        self.assertFalse(self.store_path.exists())

    def test_link_status_and_revoke_keep_the_secret_out_of_responses_and_company_file(self):
        path = str(self.path)
        status, data = self.call("GET", "/api/banking/simplefin?path=" + path, token=self.admin)
        self.assertEqual(status, 200, data)
        self.assertIs(data["credential"]["connected"], False)
        self.assertIsNone(data["last_sync"])
        self.assertNotIn(SECRET, json.dumps(data))

        status, data = self.call("POST", "/api/banking/simplefin/connect", {"path": path}, token=self.admin)
        self.assertEqual(status, 400, data)
        status, data = self.call("POST", "/api/banking/simplefin/connect",
                                 {"path": path, "setup_token": "not-base64!!"}, token=self.admin)
        self.assertEqual(status, 400, data)
        self.assertFalse(self.store_path.exists())
        status, data = self.call("POST", "/api/banking/simplefin/connect",
                                 {"path": path, "setup_token": "abc", "access_url": self.good_url}, token=self.admin)
        self.assertEqual(status, 400, data)
        status, data = self.call("POST", "/api/banking/simplefin/connect",
                                 {"path": path, "access_url": f"http://u:{SECRET}@bridge.example/simplefin"},
                                 token=self.admin)
        self.assertEqual(status, 400, data)
        self.assertNotIn(SECRET, json.dumps(data))
        self.assertFalse(self.store_path.exists())

        status, data = self.call("POST", "/api/banking/simplefin/connect",
                                 {"path": path, "access_url": self.good_url}, token=self.admin)
        self.assertEqual(status, 200, data)
        self.assertIs(data["credential"]["connected"], True)
        self.assertEqual(data["credential"]["source"], "store")
        self.assertEqual(data["credential"]["host"], "bridge.example")
        self.assertNotIn(SECRET, json.dumps(data))
        # The machine-local credential store holds the access URL by design (owner-only permissions);
        # the company file and API responses must never hold it.
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(self.store_path.stat().st_mode), 0o600)
        self.assertNotIn(SECRET.encode(), self.path.read_bytes())

        status, data = self.call("GET", "/api/banking/simplefin?path=" + path, token=self.viewer)
        self.assertEqual(status, 200, data)
        self.assertIs(data["credential"]["connected"], True)
        self.assertNotIn(SECRET, json.dumps(data))

        status, data = self.call("POST", "/api/banking/simplefin/revoke", {"path": path}, token=self.admin)
        self.assertEqual(status, 200, data)
        self.assertIs(data["removed"], True)
        self.assertIs(data["credential"]["connected"], False)
        self.assertFalse(self.store_path.exists())
        status, data = self.call("POST", "/api/banking/simplefin/revoke", {"path": path}, token=self.admin)
        self.assertEqual(status, 200, data)
        self.assertIs(data["removed"], False)

    def test_blank_sync_uses_the_saved_credential_and_records_a_sanitized_failure(self):
        path = str(self.path)
        url = f"https://synthetic-user:{SECRET}@127.0.0.1:1/simplefin"
        status, data = self.call("POST", "/api/banking/simplefin/connect",
                                 {"path": path, "access_url": url}, token=self.admin)
        self.assertEqual(status, 200, data)
        status, data = self.call("POST", "/api/banking/sync", {
            "path": path, "access_url": "", "bank_account_id": "a" * 32, "since": "2026-01-01"}, token=self.admin)
        self.assertEqual(status, 400, data)
        self.assertIn("could not reach", data["error"].lower())
        self.assertNotIn("no simplefin access url", data["error"].lower())
        self.assertNotIn(SECRET, json.dumps(data))
        status, data = self.call("GET", "/api/banking/simplefin?path=" + path, token=self.admin)
        self.assertEqual(status, 200, data)
        last = data["last_sync"]
        self.assertIs(last["ok"], False)
        self.assertNotIn(SECRET, json.dumps(data))
        self.assertIn("could not reach", last["error"].lower())
        self.assertIsNone(last.get("last_success_at"))
        self.assertNotIn(SECRET.encode(), self.path.read_bytes())


if __name__ == "__main__":
    unittest.main()
