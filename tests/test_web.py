"""Web API tests: auth, roles, reads and writes against the controlled test engine. Synthetic only."""
import json
import tempfile
import threading
import unittest
from decimal import Decimal as D
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

from aera import encryption, security
from aera.company import CompanyService
from aera.loans import LoanRecord
from aera.assets import Asset
from aera.storage import CompanyStore
from aera.web import make_server
from tests.test_company import WorkflowOnlyEngine


class WebApiTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1] / ".runtime"
        root.mkdir(exist_ok=True)
        self.folder = tempfile.TemporaryDirectory(prefix="aera-web-", dir=root)
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "Web.aera"
        self.service = CompanyService(WorkflowOnlyEngine())
        self.service.create(self.path, name="Synthetic web company")
        security.create_user(CompanyStore(self.path), "admin", "synthetic-admin-pass", role="admin")
        security.create_user(CompanyStore(self.path), "viewer", "synthetic-user-pass", role="user")
        self.server = make_server("127.0.0.1", 0, engine=WorkflowOnlyEngine())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def call(self, method, route, body=None, token=None):
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = Request(self.base + route, data=data, method=method)
        request.add_header("Content-Type", "application/json")
        if token:
            request.add_header("Authorization", "Bearer " + token)
        try:
            with urlopen(request) as response:
                text = response.read().decode("utf-8")
                return response.status, (json.loads(text) if text.startswith(("{", "[")) else text)
        except HTTPError as error:
            text = error.read().decode("utf-8")
            return error.code, (json.loads(text) if text.startswith(("{", "[")) else text)

    def login(self, username, password, path=None):
        status, data = self.call("POST", "/api/login", {"path": str(path or self.path), "username": username, "password": password})
        self.assertEqual(status, 200, data)
        return data["token"]

    def test_login_refuses_wrong_password_and_missing_token(self):
        status, data = self.call("POST", "/api/login", {"path": str(self.path), "username": "admin", "password": "bad-password"})
        self.assertEqual(status, 401)
        status, data = self.call("GET", "/api/dashboard?path=" + str(self.path))
        self.assertEqual(status, 401)
        with urlopen(self.base + "/") as response:
            self.assertEqual(response.status, 200)
            self.assertIn(b"Aera Web", response.read())

    def test_user_role_cannot_edit_or_manage_users(self):
        token = self.login("viewer", "synthetic-user-pass")
        status, _ = self.call("GET", "/api/users?path=" + str(self.path), token=token)
        self.assertEqual(status, 403)
        status, data = self.call("POST", "/api/accounts", {"path": str(self.path), "action": "create",
                                                           "name": "Synthetic", "account_type": "EXPENSE",
                                                           "parent_id": "0" * 32}, token=token)
        self.assertEqual(status, 403)

    def test_admin_posts_journal_and_reads_it_back(self):
        token = self.login("admin", "synthetic-admin-pass")
        bank, income = "a" * 32, "b" * 32
        status, data = self.call("POST", "/api/postings", {
            "path": str(self.path), "posted_on": "2026-02-01", "description": "Synthetic sale",
            "splits": [{"account_id": bank, "value": "25.00"}, {"account_id": income, "value": "-25.00"}]},
            token=token)
        self.assertEqual(status, 201, data)
        status, data = self.call("GET", "/api/postings?path=" + str(self.path), token=token)
        self.assertEqual(status, 200)
        self.assertEqual(len(data["postings"]), 1)
        self.assertEqual(data["postings"][0]["description"], "Synthetic sale")

    def test_assets_loans_and_taxora_round_trip(self):
        token = self.login("admin", "synthetic-admin-pass")
        status, data = self.call("POST", "/api/assets", {
            "path": str(self.path), "asset_id": "A1", "description": "Synthetic laptop",
            "acquisition_date": "2026-01-05", "placed_in_service": "2026-01-10", "cost": "1200.00",
            "depreciable": True, "depreciable_reason": "Equipment over one year", "business_use_pct": "100"},
            token=token)
        self.assertEqual(status, 201, data)
        status, data = self.call("POST", "/api/loans", {
            "path": str(self.path), "loan_id": "L1", "name": "Synthetic loan",
            "principal": "5000.00", "annual_rate": "0.05", "periods": 12}, token=token)
        self.assertEqual(status, 201, data)
        status, assets = self.call("GET", "/api/assets?path=" + str(self.path), token=token)
        self.assertEqual([a["asset_id"] for a in assets], ["A1"])
        status, loans = self.call("GET", "/api/loans?path=" + str(self.path), token=token)
        self.assertEqual([l["loan_id"] for l in loans], ["L1"])
        status, payload = self.call("GET", "/api/taxora?path=" + str(self.path), token=token)
        self.assertEqual(status, 200)
        self.assertEqual(payload["assets"][0]["asset_id"], "A1")

    def test_setup_creates_first_admin_only_when_no_users(self):
        other = Path(self.folder.name) / "Empty.aera"
        service = CompanyService(WorkflowOnlyEngine())
        service.create(other, name="Synthetic empty")
        status, data = self.call("POST", "/api/setup", {"path": str(other), "username": "founder", "password": "synthetic-founder-pass"})
        self.assertEqual(status, 201, data)
        status, data = self.call("POST", "/api/setup", {"path": str(other), "username": "again", "password": "synthetic-founder-pass"})
        self.assertEqual(status, 409)
        self.assertEqual(self.login("founder", "synthetic-founder-pass", other) is not None, True)

    def test_encrypted_company_login_unlocks_file(self):
        other = Path(self.folder.name) / "Locked.aera"
        service = CompanyService(WorkflowOnlyEngine())
        service.create(other, name="Synthetic locked", password="synthetic-company-pass")
        self.addCleanup(lambda: encryption.forget_key(other))
        security.create_user(CompanyStore(other), "admin", "synthetic-admin-pass", role="admin")
        encryption.forget_key(other)
        status, data = self.call("POST", "/api/login", {"path": str(other), "username": "admin",
                                                        "password": "synthetic-admin-pass",
                                                        "company_password": "synthetic-company-pass"})
        self.assertEqual(status, 200, data)

    def test_write_without_engine_is_refused(self):
        server = make_server("127.0.0.1", 0, engine=None, engine_error="synthetic no engine")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_address[1]}"

        def call(method, route, body=None, token=None):
            request = Request(base + route, data=None if body is None else json.dumps(body).encode(), method=method)
            request.add_header("Content-Type", "application/json")
            if token:
                request.add_header("Authorization", "Bearer " + token)
            try:
                with urlopen(request) as response:
                    return response.status, json.loads(response.read().decode())
            except HTTPError as error:
                return error.code, json.loads(error.read().decode())

        status, data = call("POST", "/api/login", {"path": str(self.path), "username": "admin", "password": "synthetic-admin-pass"})
        token = data["token"]
        status, data = call("POST", "/api/postings", {"path": str(self.path), "posted_on": "2026-02-01",
                                                      "description": "x", "splits": []}, token=token)
        self.assertEqual(status, 503)
        self.assertIn("native engine", data["error"])


if __name__ == "__main__":
    unittest.main()
